"""Run with python -m scripts.compare_wiki [--bge]. Synthetic fixtures only."""

import asyncio, json, hashlib, sys, time, tempfile, os, statistics
from pathlib import Path
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker
from scripts.eval_wiki_rag import CharacterVectors, OriginalQuery, DATA, ROOT
from backend.rag.database import create_rag_engine, init_rag_database
from backend.rag.store import PgVectorStore
from backend.rag.utils import RAGPipeline, VectorRetriever, KeywordRetriever
from backend.knowledge.compiler import compile_version, pages, publish
from backend.knowledge.retriever import navigate, MODES
from backend.schemas import AccessScope


class Frozen:
    def __init__(self, provider, inputs):
        self.cache = dict(zip(inputs, provider.embed_documents(inputs), strict=True))

    def embed_query(self, q):
        return self.cache[q]

    def embed_documents(self, docs):
        return [self.cache[d] for d in docs]


async def measure(engine, provider, sources, cases, *, v2=False):
    init_rag_database(engine)
    sessions = sessionmaker(bind=engine)
    scope = AccessScope(user_id="editor")
    store = PgVectorStore(
        sessions, provider, "synthetic", scope=scope, offline_import=True
    )
    store.ensure_knowledge_base("Synthetic", "fixed")
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO users(user_id,created_at,updated_at,role) VALUES('editor','','','admin')"
            )
        )
    for key, body in sources.items():
        store.replace_document(
            key, key, [dict(chunk_id=key, chunk_index=0, content=body)]
        )
        with sessions.begin() as db:
            version = db.scalar(
                text("SELECT source_version_id FROM chunks WHERE id=:k"), dict(k=key)
            )
            compile_version(db, version)
            assert not pages(db, scope, key)
            for p in pages(db, scope, key, True):
                publish(db, scope, key, p["id"], p["digest"])
    pipe = RAGPipeline(OriginalQuery(), VectorRetriever(store), KeywordRetriever(store))
    if v2:
        from scripts.wiki_v2 import compare

        return await compare(pipe, store, cases, sources)
    rows = []
    for i, (kind, labels, q) in enumerate(cases):
        gold = set(labels.split(",")) if labels != "-" else set()
        assert gold <= sources.keys()
        for mode in MODES:
            start = time.perf_counter()
            docs = (
                (await pipe.run(q, final_top_n=4)).final_docs
                if mode != "wiki_only"
                else []
            )
            hits = navigate(store, q, docs, mode, 4)
            ids = [d.doc_id for d in hits]
            rows.append(
                dict(
                    case=i + 1,
                    kind=kind,
                    mode=mode,
                    ids=ids,
                    recall=len(gold.intersection(ids)) / len(gold) if gold else None,
                    ms=round((time.perf_counter() - start) * 1000, 2),
                    trace=[
                        {
                            k: v
                            for k, v in d.metadata.items()
                            if k in ("revision_id", "claim_id", "source_version_id")
                        }
                        for d in hits
                    ],
                )
            )
    for i, key in enumerate(list(sources)[:10]):
        if i % 3 == 0:
            store.replace_document(
                key, key, [dict(chunk_id=key, chunk_index=0, content=sources["C1"])]
            )
        else:
            with sessions.begin() as db:
                db.execute(
                    text(
                        "DELETE FROM documents WHERE id=:k"
                        if i % 3 == 1
                        else "UPDATE source_versions SET status='superseded' WHERE document_id=:k"
                    ),
                    dict(k=key),
                )
        with sessions.begin() as db:
            assert not pages(db, scope, key)
        assert key not in [
            r.chunk_id for r in store.vector_search(sources[key], top_k=40)
        ]
        assert key not in [
            r.doc_id for r in navigate(store, sources[key], [], "wiki_only", 40)
        ]
    return rows


if __name__ == "__main__":
    import pgserver

    os.environ["LC_ALL"] = "C"
    files = [DATA / "sources_manifest.json", DATA / "holdout.tsv"]
    sources = json.loads(files[0].read_text())
    cases = [l.split("\t") for l in files[1].read_text().splitlines()]
    provider = CharacterVectors()
    name = "proxy"
    if "--bge" in sys.argv:
        from dotenv import load_dotenv
        from backend.rag.model import SiliconFlowEmbeddings

        load_dotenv()
        provider = SiliconFlowEmbeddings()
        provider.client = provider.client.with_options(timeout=20, max_retries=0)
        name = "bge-m3"
    v2 = "--v2" in sys.argv
    inputs = list(sources.values()) + [c[2] for c in cases]
    if v2:
        from scripts.wiki_v2 import CONFIG, MODES, split_query

        files.append(DATA / "regression_v2.jsonl")
        inputs.extend(part for _, _, q in cases for part in split_query(q))
    try:
        frozen = Frozen(provider, list(dict.fromkeys(inputs)))
    except Exception as exc:
        sys.exit(type(exc).__name__)
    with tempfile.TemporaryDirectory(dir="/tmp") as directory:
        with pgserver.get_server(Path(directory) / "db") as server:
            engine = create_rag_engine(
                server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
            )
            try:
                rows = asyncio.run(measure(engine, frozen, sources, cases, v2=v2))
            finally:
                engine.dispose()
    report = dict(
        model=name,
        events=0 if v2 else 10,
        sha256={p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in files},
        rows=rows,
    )
    if v2:
        report["config"] = CONFIG
        for key, value in (
            ("config", CONFIG),
            ("model", dict(name=name, vectors=frozen.cache)),
        ):
            report["sha256"][key] = hashlib.sha256(
                json.dumps(value, sort_keys=True).encode()
            ).hexdigest()
        name = "v2_" + name
    (DATA / f"comparison_{name}.json").write_text(
        json.dumps(report, ensure_ascii=False) + "\n"
    )
    for mode in MODES:
        group = [r for r in rows if r["mode"] == mode]
        print(
            mode,
            statistics.mean(r["recall"] for r in group if r["recall"] is not None),
            statistics.median(r["ms"] for r in group),
        )
