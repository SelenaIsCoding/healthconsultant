"""Runtime failure and event-loop behavior at the retrieval entry point."""

import asyncio
import threading
from unittest.mock import Mock
import pytest
from backend.rag.utils import RAGPipeline, RetrievedDoc
from scripts.eval_wiki_rag import OriginalQuery


def test_failed_diagnostics_preserve_results_and_reactor_progress():
    async def run():
        loop = asyncio.get_running_loop()
        events = []

        def blocking_operation(name):
            done = threading.Event()
            loop.call_soon_threadsafe(done.set)
            events.append((name, done.wait(1)))

        def rerank(query, docs, top_n):
            blocking_operation("rerank")
            return docs[:top_n]

        def log(*args):
            blocking_operation("log")
            raise OSError("unavailable")

        vectors = Mock()
        vectors.batch_retrieve.return_value = [
            RetrievedDoc("abc", "synthetic", "vector")
        ]
        pipeline = RAGPipeline(
            OriginalQuery(),
            vectors,
            reranker=Mock(rerank=rerank),
            retrieval_store=Mock(log_retrieval=log),
        )
        result = await pipeline.run("synthetic")
        assert result.diagnostics_degraded
        assert result.final_docs[0].doc_id == "abc"
        assert events == [("rerank", True), ("log", True)]
        vectors.batch_retrieve.assert_called_once()

    asyncio.run(run())


def test_empty_retrieval_and_provider_timeout_are_distinct():
    vectors = Mock()
    pipeline = RAGPipeline(OriginalQuery(), vectors)
    vectors.batch_retrieve.return_value = []
    assert asyncio.run(pipeline.run("empty")).final_docs == []
    vectors.batch_retrieve.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        asyncio.run(pipeline.run("timeout"))
