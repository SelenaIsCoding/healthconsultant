"""Wiki only routes to reviewed original chunks. No generated page is evidence."""

import re
from sqlalchemy import text
from backend.knowledge.compiler import TOPICS
from backend.rag.utils import RetrievedDoc

MODES = ("baseline", "wiki_only", "wiki_source")


def navigate(store, query, docs, mode, limit, *, candidate_limit=None):
    if mode == "baseline":
        return docs[:limit]
    if mode not in MODES:
        raise ValueError("invalid retrieval mode")
    topics = [k for k, p in TOPICS.items() if re.search(p, query, re.I)]
    if not topics:
        return [] if mode == "wiki_only" else docs[:limit]
    vector = store.embedding_provider.embed_query(query)
    with store.session_factory() as db:
        rows = db.execute(
            text(
                """SELECT b.id,b.document_id,b.content,b.metadata,v.id AS version,v.title,r.id AS revision,c.id AS claim,r.topic,
        1-(b.embedding <=> cast(:vec AS vector)) AS score FROM wiki_revisions r
        JOIN wiki_claims c ON c.revision_id=r.id JOIN chunks b ON b.id=c.chunk_id
        JOIN source_versions v ON v.id=r.version_id JOIN knowledge_bases k ON k.id=b.knowledge_base_id
        WHERE r.state='published' AND v.status='active' AND r.topic=ANY(:topics)
        AND c.quote=substring(b.content FROM c.start_pos+1 FOR c.end_pos-c.start_pos)
        AND (k.visibility='public' OR (k.visibility='private' AND k.owner_user_id=:u))
        AND (:all_kb OR k.id=:kb)
        ORDER BY score DESC,b.id,r.topic LIMIT :n"""
            ),
            dict(
                vec=str(list(map(float, vector))),
                topics=topics,
                u=store.scope.user_id if store.scope else "",
                all_kb=store.knowledge_base_id is None,
                kb=store.knowledge_base_id or "",
                n=candidate_limit if candidate_limit is not None else limit * 5,
            ),
        ).mappings()
        wiki = [
            RetrievedDoc(
                row.id,
                row.content,
                "wiki",
                title=row.title,
                document_id=row.document_id,
                score=row.score,
                vector_score=row.score,
                metadata={
                    **(row.metadata or {}),
                    "source_version_id": str(row.version),
                    "revision_id": str(row.revision),
                    "claim_id": str(row.claim),
                    "topic": row.topic,
                },
            )
            for row in rows
        ]
    combined = {}
    for i in range(max(len(wiki), len(docs))):
        if i < len(wiki):
            combined.setdefault(wiki[i].doc_id, wiki[i])
        if mode == "wiki_source" and i < len(docs):
            combined.setdefault(docs[i].doc_id, docs[i])
    return list(combined.values())[:limit]
