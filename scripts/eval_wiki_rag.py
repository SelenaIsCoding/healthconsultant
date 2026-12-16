"""Reproducible offline development baseline on disposable PostgreSQL."""

import asyncio
import hashlib
import json
import os
import tempfile
import time
from pathlib import Path

from sqlalchemy.orm import sessionmaker

from backend.rag.database import (
    create_rag_engine,
    init_rag_database,
    DEFAULT_EMBEDDING_DIMENSION,
)
from backend.rag.store import PgVectorStore
from backend.rag.utils import RAGPipeline, KeywordRetriever, VectorRetriever

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "eval/wiki_rag"


class CharacterVectors:
    """Deterministic lexical proxy, never used for production embeddings."""

    def embed_query(self, text):
        text = "".join(text.lower().split())
        vector = [0.0] * DEFAULT_EMBEDDING_DIMENSION
        for n in (1, 2):
            for i in range(len(text) - n + 1):
                digest = hashlib.sha256(text[i : i + n].encode()).digest()
                vector[int.from_bytes(digest[:4], "big") % len(vector)] += 1
        return vector

    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]


class OriginalQuery:
    async def expand_queries(self, user_query, **kwargs):
        return [user_query]


async def measure(engine):
    sources = json.loads((DATA / "sources_manifest.json").read_text())
    cases = [
        json.loads(line) for line in (DATA / "questions.jsonl").read_text().splitlines()
    ]
    init_rag_database(engine)
    store = PgVectorStore(
        sessionmaker(bind=engine), CharacterVectors(), "synthetic", offline_import=True
    )
    store.ensure_knowledge_base("Synthetic", "character-hash")
    for key, content in sources.items():
        store.replace_document(
            key, key, [dict(chunk_id=key, chunk_index=0, content=content)]
        )
    pipeline = RAGPipeline(
        OriginalQuery(), VectorRetriever(store), KeywordRetriever(store)
    )
    rows = []
    for case in cases:
        gold = set(case["gold_source_locators"])
        if not gold <= sources.keys():
            raise ValueError(case["case_id"])
        start = time.perf_counter()
        result = await pipeline.run(case["question"], final_top_n=4)
        ids = [doc.doc_id for doc in result.final_docs]
        rows.append(
            dict(
                case_id=case["case_id"],
                hits=ids,
                recall=len(gold.intersection(ids)) / len(gold) if gold else None,
                ms=round(1000 * (time.perf_counter() - start), 2),
            )
        )
    scored = [r["recall"] for r in rows if r["recall"] is not None]
    files = [
        DATA / "sources_manifest.json",
        DATA / "questions.jsonl",
        Path(__file__).resolve(),
        *(
            ROOT / "backend/rag" / name
            for name in ("database.py", "store.py", "utils.py")
        ),
    ]
    return dict(
        mode="baseline",
        embedding="character-hash",
        dim=DEFAULT_EMBEDDING_DIMENSION,
        top_k=4,
        query_expansion=False,
        generator=None,
        rows=rows,
        scored=len(scored),
        macro_recall=sum(scored) / len(scored),
        complete=sum(r == 1 for r in scored),
        snapshot={
            str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in files
        },
    )


def main():
    import pgserver

    os.environ["LC_ALL"] = "C"
    with tempfile.TemporaryDirectory(dir="/tmp") as folder:
        with pgserver.get_server(Path(folder) / "db") as server:
            engine = create_rag_engine(
                server.get_uri().replace("postgresql://", "postgresql+psycopg://", 1)
            )
            try:
                report = asyncio.run(measure(engine))
            finally:
                engine.dispose()
    output = ROOT / ".private/eval/dev-baseline.json"
    output.parent.mkdir(exist_ok=True, parents=True)
    output.write_text(json.dumps(report, indent=2) + "\n")
    print(report["scored"], report["macro_recall"], report["complete"])


if __name__ == "__main__":
    main()
