"""Repository and retrieval implementations backed by PostgreSQL/pgvector."""

from __future__ import annotations

import time
import hashlib
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from sqlalchemy import delete, func, select

from backend.knowledge.models import SourceVersion
from backend.knowledge.repositories import eligible_chunks, require_write
from .database import Chunk, KnowledgeBase, RAGDocument, RetrievalLog


@dataclass
class SearchRow:
    chunk_id: str
    document_id: str
    content: str
    metadata: dict
    score: float


class PgVectorStore:
    """Owns chunk persistence plus vector and PostgreSQL FTS queries."""

    def __init__(
        self,
        session_factory,
        embedding_provider,
        knowledge_base_id: str,
        *,
        scope=None,
        offline_import=False,
    ):
        self.scope = scope
        self.offline_import = offline_import
        self.session_factory = session_factory
        self.embedding_provider = embedding_provider
        self.knowledge_base_id = knowledge_base_id

    def ensure_knowledge_base(
        self, name: str, embedding_model: str, description: str = ""
    ):
        with self.session_factory.begin() as session:
            if not self.offline_import:
                raise PermissionError("Use the offline importer")
            item = session.get(KnowledgeBase, self.knowledge_base_id)
            if item is None:
                session.add(
                    KnowledgeBase(
                        id=self.knowledge_base_id,
                        name=name,
                        visibility="public",
                        description=description,
                        embedding_model=embedding_model,
                    )
                )

    def has_chunks(self) -> bool:
        with self.session_factory() as session:
            count = session.scalar(
                select(func.count(Chunk.id)).where(
                    (
                        Chunk.knowledge_base_id == self.knowledge_base_id
                        if self.knowledge_base_id is not None
                        else True
                    ),
                    eligible_chunks(self.scope),
                )
            )
            return bool(count)

    def replace_document(
        self, document_id: str, file_path: str, chunks: Iterable[dict]
    ):
        chunks = list(chunks)
        vectors = self.embedding_provider.embed_documents(
            [row["content"] for row in chunks]
        )
        if len(vectors) != len(chunks):
            raise ValueError("Embedding count does not match chunk count")
        path = Path(file_path)
        with self.session_factory.begin() as session:
            self._check_write(session)
            document = session.get(RAGDocument, document_id)
            if document and document.knowledge_base_id != self.knowledge_base_id:
                raise PermissionError("Source unavailable")
            if document is None:
                document = RAGDocument(
                    id=document_id,
                    knowledge_base_id=self.knowledge_base_id,
                    filename=path.name,
                    file_path=str(path),
                    file_type=path.suffix.lower(),
                    file_size=path.stat().st_size if path.exists() else None,
                )
                session.add(document)
                session.flush()
            versions = session.scalars(
                select(SourceVersion).where(SourceVersion.document_id == document_id)
            ).all()
            if any(v.status == "legacy_unverified" for v in versions):
                raise PermissionError("Legacy source requires verification")
            for v in versions:
                if v.status == "active":
                    v.status = "superseded"
            session.flush()
            version = SourceVersion(
                document_id=document_id,
                version_no=max((v.version_no for v in versions), default=0) + 1,
                title=path.name,
                source_type="local",
                status="active",
                parser_version="legacy-import-v1",
                content_sha256=(
                    hashlib.sha256(path.read_bytes()).hexdigest()
                    if path.is_file()
                    else None
                ),
            )
            session.add(version)
            session.flush()
            document.parse_status = "completed"
            document.embedding_status = "completed"
            document.chunk_count = len(chunks)
            for row, vector in zip(chunks, vectors):
                session.add(
                    Chunk(
                        id=uuid.uuid4().hex if versions else row["chunk_id"],
                        source_version_id=version.id,
                        knowledge_base_id=self.knowledge_base_id,
                        document_id=document_id,
                        chunk_index=row["chunk_index"],
                        content=row["content"],
                        page_no=row.get("page_no"),
                        token_count=row.get("token_count"),
                        chunk_metadata=row.get("metadata", {}),
                        embedding=vector,
                    )
                )

    def _check_write(self, session):
        if self.offline_import:
            kb = session.get(
                KnowledgeBase, self.knowledge_base_id, with_for_update=True
            )
            if not kb or kb.visibility != "public":
                raise PermissionError("Offline imports require a verified public KB")
        else:
            require_write(session, self.knowledge_base_id, self.scope)

    def delete_document(self, document_id: str):
        with self.session_factory.begin() as session:
            self._check_write(session)
            session.execute(
                delete(RAGDocument).where(
                    RAGDocument.id == document_id,
                    RAGDocument.knowledge_base_id == self.knowledge_base_id,
                )
            )

    def vector_search(self, query: str, top_k: int = 20) -> list[SearchRow]:
        vector = self.embedding_provider.embed_query(query)
        distance = Chunk.embedding.cosine_distance(vector)
        statement = (
            select(Chunk, (1.0 - distance).label("score"))
            .where(
                (
                    Chunk.knowledge_base_id == self.knowledge_base_id
                    if self.knowledge_base_id is not None
                    else True
                ),
                eligible_chunks(self.scope),
            )
            .order_by(distance)
            .limit(top_k)
        )
        return self._search(statement)

    def keyword_search(self, query: str, top_k: int = 20) -> list[SearchRow]:
        document = func.to_tsvector("simple", Chunk.content)
        terms = func.websearch_to_tsquery("simple", query)
        rank = func.ts_rank_cd(document, terms)
        statement = (
            select(Chunk, rank.label("score"))
            .where(
                (
                    Chunk.knowledge_base_id == self.knowledge_base_id
                    if self.knowledge_base_id is not None
                    else True
                ),
                eligible_chunks(self.scope),
                document.op("@@")(terms),
            )
            .order_by(rank.desc())
            .limit(top_k)
        )
        return self._search(statement)

    def _search(self, statement) -> list[SearchRow]:
        with self.session_factory() as session:
            rows = session.execute(statement).all()
            return [
                SearchRow(
                    chunk.id,
                    chunk.document_id,
                    chunk.content,
                    dict(
                        chunk.chunk_metadata or {},
                        source_version_id=str(chunk.source_version_id),
                    ),
                    float(score or 0.0),
                )
                for chunk, score in rows
            ]

    def log_retrieval(
        self,
        query: str,
        started_at: float,
        final_docs,
        vector_docs,
        keyword_docs,
        rerank_docs,
    ):
        def dump(docs):
            return [
                {
                    "chunk_id": doc.doc_id,
                    "score": doc.score,
                    "rerank_score": doc.rerank_score,
                }
                for doc in docs
            ]

        with self.session_factory.begin() as session:
            session.add(
                RetrievalLog(
                    id=str(uuid.uuid4()),
                    query=query,
                    knowledge_base_id=self.knowledge_base_id or "scoped",
                    retrieved_chunk_ids=[doc.doc_id for doc in final_docs],
                    vector_results=dump(vector_docs),
                    keyword_results=dump(keyword_docs),
                    rerank_results=dump(rerank_docs),
                    latency_ms=round((time.perf_counter() - started_at) * 1000),
                )
            )
