"""Factory and compatibility helpers for constructing the RAG pipeline."""

import json
import asyncio
import hashlib
import os
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx


# =========================
# 数据结构
# =========================


@dataclass
class RetrievedDoc:
    doc_id: str
    content: str
    source: str  # vector / bm25 / lightrag
    title: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    score: Optional[float] = None
    rank: Optional[int] = None
    rerank_score: Optional[float] = None
    document_id: Optional[str] = None
    vector_score: Optional[float] = None
    keyword_score: Optional[float] = None
    fusion_score: Optional[float] = None


@dataclass
class PipelineResult:
    queries: List[str]
    vector_docs: List[RetrievedDoc]
    bm25_docs: List[RetrievedDoc]
    lightrag_docs: List[RetrievedDoc]
    fused_docs: List[RetrievedDoc]
    final_docs: List[RetrievedDoc]
    rag_context: str
    diagnostics_degraded: bool = False


# =========================
# 通用工具
# =========================


def stable_doc_id(text: str, prefix: str = "doc") -> str:
    digest = hashlib.md5(text.encode("utf-8")).hexdigest()
    return f"{prefix}::{digest}"


def build_rag_context(docs: List[RetrievedDoc]) -> str:
    """
    把最终文档块拼成可直接注入 AnswerBot 的上下文。
    """
    lines = []
    for i, doc in enumerate(docs, start=1):
        title = (
            doc.title
            or doc.metadata.get("title")
            or doc.metadata.get("source")
            or doc.source
        )
        lines.append(
            f"[知识片段{i}] 来源={doc.source} 标题={title}\n{doc.content.strip()}"
        )
    return "\n\n".join(lines)


# =========================
# Multi-Query 查询改写
# =========================


class QueryPlanner:
    """
    依赖一个有 _aask(prompt=...) 方法的 llm 对象。
    例如你项目里的 OpenaiApi。
    """

    def __init__(self, llm):
        self.llm = llm

    async def expand_queries(
        self,
        user_query: str,
        scene_label: str = "",
        scene_attr: Optional[Dict[str, Any]] = None,
        max_queries: int = 4,
    ) -> List[str]:
        scene_attr = scene_attr or {}

        prompt = f"""
你是一个检索查询改写助手。
请基于用户问题，生成 {max_queries} 个不同但相关的检索查询，用于提升知识库召回覆盖率。

要求：
1. 保留原意，不要胡乱扩展。
2. 优先覆盖：原问题、相关症状/概念、风险排查、处理建议。
3. 输出 JSON 数组，不要输出其他内容。
4. 每个查询尽量简洁、适合知识库检索。

用户问题: {user_query}
场景标签: {scene_label}
场景属性: {json.dumps(scene_attr, ensure_ascii=False)}
"""
        queries: List[str] = []
        try:
            raw = await self.llm._aask(prompt=prompt)
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                queries = [str(x).strip() for x in parsed if str(x).strip()]
        except Exception:
            queries = []

        if user_query not in queries:
            queries.insert(0, user_query)

        deduped = []
        seen = set()
        for q in queries:
            key = q.strip().lower()
            if key and key not in seen:
                seen.add(key)
                deduped.append(q)

        return deduped[:max_queries]


# =========================
# 向量检索
# =========================


class VectorRetriever:
    def __init__(self, vectordb, default_k: int = 20):
        self.vectordb = vectordb
        self.default_k = default_k

    def retrieve(self, query: str, k: Optional[int] = None) -> List[RetrievedDoc]:
        k = k or self.default_k
        rows = self.vectordb.vector_search(query, top_k=k)

        results = []
        for rank, row in enumerate(rows, start=1):
            results.append(
                RetrievedDoc(
                    doc_id=row.chunk_id,
                    document_id=row.document_id,
                    content=row.content,
                    source="vector",
                    title=row.metadata.get("title"),
                    metadata=row.metadata,
                    score=row.score,
                    vector_score=row.score,
                    rank=rank,
                )
            )
        return results

    def batch_retrieve(
        self, queries: List[str], k: Optional[int] = None
    ) -> List[RetrievedDoc]:
        merged = []
        for q in queries:
            merged.extend(self.retrieve(q, k=k))
        return merged


# =========================
# BM25 检索
# =========================


class BM25Retriever:
    """
    简化版 BM25。
    中文先用 char-level tokenize 保证能跑通。
    后面你可以替换为 jieba 分词。
    """

    def __init__(self, corpus_docs: List[dict], default_k: int = 8):
        """
        corpus_docs:
        [
            {"doc_id": "...", "content": "...", "title": "...", "metadata": {...}},
            ...
        ]
        """
        try:
            from rank_bm25 import BM25Okapi
        except ImportError as exc:
            raise RuntimeError(
                "rank-bm25 is required for the legacy BM25 retriever"
            ) from exc
        self.corpus_docs = corpus_docs
        self.default_k = default_k
        self.tokenized_corpus = [self._tokenize(x["content"]) for x in corpus_docs]
        self.bm25 = BM25Okapi(self.tokenized_corpus)

    def _tokenize(self, text: str):
        return list(text)

    def retrieve(self, query: str, k: Optional[int] = None) -> List[RetrievedDoc]:
        k = k or self.default_k
        tokenized_query = self._tokenize(query)
        scores = self.bm25.get_scores(tokenized_query)

        ranked: List[Tuple[int, float]] = sorted(
            enumerate(scores), key=lambda x: x[1], reverse=True
        )[:k]

        results = []
        for rank, (idx, score) in enumerate(ranked, start=1):
            row = self.corpus_docs[idx]
            results.append(
                RetrievedDoc(
                    doc_id=row["doc_id"],
                    content=row["content"],
                    source="bm25",
                    title=row.get("title"),
                    metadata=row.get("metadata", {}),
                    score=float(score),
                    rank=rank,
                )
            )
        return results

    def batch_retrieve(
        self, queries: List[str], k: Optional[int] = None
    ) -> List[RetrievedDoc]:
        merged = []
        for q in queries:
            merged.extend(self.retrieve(q, k=k))
        return merged


class KeywordRetriever:
    """PostgreSQL full-text retriever; name kept separate from legacy BM25."""

    def __init__(self, store, default_k: int = 20):
        self.store = store
        self.default_k = default_k

    def retrieve(self, query: str, k: Optional[int] = None) -> List[RetrievedDoc]:
        rows = self.store.keyword_search(query, top_k=k or self.default_k)
        return [
            RetrievedDoc(
                doc_id=row.chunk_id,
                document_id=row.document_id,
                content=row.content,
                source="keyword",
                title=row.metadata.get("title"),
                metadata=row.metadata,
                score=row.score,
                keyword_score=row.score,
                rank=rank,
            )
            for rank, row in enumerate(rows, 1)
        ]

    def batch_retrieve(self, queries: List[str], k: Optional[int] = None):
        return [doc for query in queries for doc in self.retrieve(query, k)]


def weighted_fuse(
    vector_docs: List[RetrievedDoc],
    keyword_docs: List[RetrievedDoc],
    vector_weight: float = 0.7,
    keyword_weight: float = 0.3,
    top_n: int = 20,
) -> List[RetrievedDoc]:
    """Fuse normalized vector/keyword scores into the documented 0.7/0.3 score."""
    docs: Dict[str, RetrievedDoc] = {}
    vector_max = max((d.vector_score or 0.0 for d in vector_docs), default=1.0) or 1.0
    keyword_max = (
        max((d.keyword_score or 0.0 for d in keyword_docs), default=1.0) or 1.0
    )
    for item in vector_docs + keyword_docs:
        current = docs.setdefault(item.doc_id, item)
        current.document_id = current.document_id or item.document_id
        if item.vector_score is not None:
            current.vector_score = max(current.vector_score or 0.0, item.vector_score)
        if item.keyword_score is not None:
            current.keyword_score = max(
                current.keyword_score or 0.0, item.keyword_score
            )
    for item in docs.values():
        item.fusion_score = (
            vector_weight * (item.vector_score or 0.0) / vector_max
            + keyword_weight * (item.keyword_score or 0.0) / keyword_max
        )
        item.score = item.fusion_score
        item.source = "hybrid"
    ranked = sorted(docs.values(), key=lambda d: d.fusion_score or 0.0, reverse=True)[
        :top_n
    ]
    for rank, item in enumerate(ranked, 1):
        item.rank = rank
    return ranked


# =========================
# RRF 融合
# =========================


def rrf_fuse(
    result_sets: List[List[RetrievedDoc]], k: int = 60, top_n: int = 20
) -> List[RetrievedDoc]:
    """
    Reciprocal Rank Fusion
    """
    score_map: Dict[str, float] = {}
    doc_map: Dict[str, RetrievedDoc] = {}

    for docs in result_sets:
        for rank, doc in enumerate(docs, start=1):
            doc_id = doc.doc_id
            score_map[doc_id] = score_map.get(doc_id, 0.0) + 1.0 / (k + rank)

            if doc_id not in doc_map:
                doc_map[doc_id] = doc
            else:
                old = doc_map[doc_id]
                old.metadata.setdefault("sources", set())
                old.metadata["sources"].add(old.source)
                old.metadata["sources"].add(doc.source)

    ranked_ids = sorted(score_map.keys(), key=lambda x: score_map[x], reverse=True)[
        :top_n
    ]

    fused: List[RetrievedDoc] = []
    for rank, doc_id in enumerate(ranked_ids, start=1):
        doc = doc_map[doc_id]
        doc.score = score_map[doc_id]
        doc.rank = rank
        fused.append(doc)

    return fused


# =========================
# Rerank
# =========================


class CrossEncoderReranker:
    def __init__(self, model_name: str, device: Optional[str] = None):
        from sentence_transformers import CrossEncoder

        self.model = CrossEncoder(model_name, device=device)

    def rerank(
        self, query: str, docs: List[RetrievedDoc], top_n: int = 6
    ) -> List[RetrievedDoc]:
        if not docs:
            return []

        pairs = [[query, d.content] for d in docs]
        scores = self.model.predict(pairs)

        for doc, score in zip(docs, scores):
            doc.rerank_score = float(score)

        docs = sorted(docs, key=lambda x: x.rerank_score, reverse=True)
        return docs[:top_n]


# =========================
# LightRAG 旁路查询
# =========================


class LightRAGClient:
    """
    用 HTTP 方式旁路接入 LightRAG 服务。
    你只要把 /query 的返回格式改成自己的即可。
    """

    def __init__(self, base_url: str, timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    async def query(self, query: str, top_k: int = 6) -> List[RetrievedDoc]:
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/query",
                json={"query": query, "top_k": top_k},
            )
            resp.raise_for_status()
            data = resp.json()

        results = []
        for rank, item in enumerate(data.get("results", []), start=1):
            content = item.get("content", "") or item.get("text", "")
            title = item.get("title")
            metadata = item.get("metadata", {}) or {}
            doc_id = item.get("id") or stable_doc_id(
                f"{title}\n{content}", prefix="lightrag"
            )

            results.append(
                RetrievedDoc(
                    doc_id=doc_id,
                    content=content,
                    source="lightrag",
                    title=title,
                    metadata=metadata,
                    score=item.get("score"),
                    rank=rank,
                )
            )
        return results

    async def batch_query(
        self, queries: List[str], top_k: int = 6
    ) -> List[RetrievedDoc]:
        merged = []
        for q in queries:
            merged.extend(await self.query(q, top_k=top_k))
        return merged


# =========================
# 总 Pipeline
# =========================


class RAGPipeline:
    def __init__(
        self,
        query_planner: QueryPlanner,
        vector_retriever: VectorRetriever,
        bm25_retriever: Optional[BM25Retriever] = None,
        reranker: Optional[CrossEncoderReranker] = None,
        lightrag_client: Optional[LightRAGClient] = None,
        retrieval_store: Optional[Any] = None,
    ):
        self.query_planner = query_planner
        self.vector_retriever = vector_retriever
        self.bm25_retriever = bm25_retriever
        self.reranker = reranker
        self.lightrag_client = lightrag_client
        self.retrieval_store = retrieval_store

    def for_user(self, user_id):
        from backend.rag.store import PgVectorStore
        from backend.schemas import AccessScope

        base = self.retrieval_store
        store = PgVectorStore(
            base.session_factory,
            base.embedding_provider,
            None,
            scope=AccessScope(user_id=user_id),
        )
        return RAGPipeline(
            self.query_planner,
            VectorRetriever(store),
            KeywordRetriever(store),
            self.reranker,
            self.lightrag_client,
            store,
        )

    async def run(
        self,
        user_query: str,
        scene_label: str = "",
        scene_attr: Optional[Dict[str, Any]] = None,
        use_bm25: bool = True,
        use_lightrag: bool = False,
        query_count: int = 4,
        vector_k: int = 8,
        bm25_k: int = 8,
        lightrag_k: int = 6,
        fused_top_n: int = 20,
        final_top_n: int = 6,
    ) -> PipelineResult:
        scene_attr = scene_attr or {}
        started_at = time.perf_counter()

        queries = await self.query_planner.expand_queries(
            user_query=user_query,
            scene_label=scene_label,
            scene_attr=scene_attr,
            max_queries=query_count,
        )

        vector_docs = await asyncio.to_thread(
            self.vector_retriever.batch_retrieve, queries, k=vector_k
        )

        bm25_docs: List[RetrievedDoc] = []
        if use_bm25 and self.bm25_retriever is not None:
            bm25_docs = await asyncio.to_thread(
                self.bm25_retriever.batch_retrieve, queries, k=bm25_k
            )

        lightrag_docs: List[RetrievedDoc] = []
        if use_lightrag and self.lightrag_client is not None:
            lightrag_docs = await self.lightrag_client.batch_query(
                queries, top_k=lightrag_k
            )

        if isinstance(self.bm25_retriever, KeywordRetriever) and not lightrag_docs:
            fused_docs = weighted_fuse(vector_docs, bm25_docs, top_n=fused_top_n)
        else:
            fused_docs = rrf_fuse(
                [vector_docs, bm25_docs, lightrag_docs], k=60, top_n=fused_top_n
            )

        if self.reranker is not None:
            final_docs = await asyncio.to_thread(
                self.reranker.rerank, user_query, fused_docs, top_n=final_top_n
            )
        else:
            final_docs = fused_docs[:final_top_n]

        if getattr(self.retrieval_store, "scope", None):
            from backend.knowledge.retriever import navigate

            final_docs = await asyncio.to_thread(
                navigate,
                self.retrieval_store,
                user_query,
                final_docs,
                os.getenv("KNOWLEDGE_RETRIEVAL_MODE", "baseline"),
                final_top_n,
            )
        rag_context = build_rag_context(final_docs)

        degraded = False
        if self.retrieval_store is not None:
            try:
                await asyncio.wait_for(
                    asyncio.to_thread(
                        self.retrieval_store.log_retrieval,
                        "[redacted]",
                        started_at,
                        final_docs,
                        vector_docs,
                        bm25_docs,
                        final_docs if self.reranker else [],
                    ),
                    timeout=2,
                )
            except Exception:
                # Diagnostic writes are independent of required citation persistence.
                degraded = True

        return PipelineResult(
            queries=queries,
            vector_docs=vector_docs,
            bm25_docs=bm25_docs,
            lightrag_docs=lightrag_docs,
            fused_docs=fused_docs,
            final_docs=final_docs,
            rag_context=rag_context,
            diagnostics_degraded=degraded,
        )


# =========================
# 构建辅助函数
# =========================


def create_rag_pipeline(
    embedding_func,
    llm,
    persist_directory: Optional[str] = None,
    data_path: Optional[str] = None,
    force_rebuild: bool = False,
    chunk_size: int = 1000,
    chunk_overlap: int = 200,
    glob: str = "**/*.txt",
    reranker_model_name: Optional[str] = None,
    reranker_device: Optional[str] = None,
    lightrag_base_url: Optional[str] = None,
    database_url: Optional[str] = None,
    knowledge_base_id: Optional[str] = None,
    auto_ingest: Optional[bool] = None,
) -> RAGPipeline:
    """
    统一创建整套 pipeline。
    """
    try:
        from .database import (
            create_session_factory,
        )
        from .store import PgVectorStore
    except ImportError as exc:
        raise RuntimeError(
            "PostgreSQL RAG dependencies are missing; install requirements.txt"
        ) from exc

    from backend.migrations.runner import require_current

    if force_rebuild or auto_ingest:
        raise ValueError("Use python -m backend.rag.ingest for offline imports")
    session_factory = create_session_factory(database_url)
    require_current(session_factory.kw["bind"])
    kb_id = knowledge_base_id or os.getenv("RAG_KNOWLEDGE_BASE_ID", "medical-default")
    store = PgVectorStore(session_factory, embedding_func, kb_id)

    vector_retriever = VectorRetriever(store, default_k=20)
    bm25_retriever = KeywordRetriever(store, default_k=20)

    query_planner = QueryPlanner(llm=llm)

    reranker = None
    if reranker_model_name:
        reranker = CrossEncoderReranker(
            model_name=reranker_model_name,
            device=reranker_device,
        )

    lightrag_client = None
    if lightrag_base_url:
        lightrag_client = LightRAGClient(base_url=lightrag_base_url)

    pipeline = RAGPipeline(
        query_planner=query_planner,
        vector_retriever=vector_retriever,
        bm25_retriever=bm25_retriever,
        reranker=reranker,
        lightrag_client=lightrag_client,
        retrieval_store=store,
    )
    return pipeline
