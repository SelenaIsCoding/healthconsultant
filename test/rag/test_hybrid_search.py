"""Tests for hybrid retrieval, ranking, and evidence filtering behavior."""

import pytest

from backend.rag.utils import RetrievedDoc, weighted_fuse


def make_doc(doc_id, vector=None, keyword=None):
    return RetrievedDoc(
        doc_id=doc_id,
        document_id=f"document-{doc_id}",
        content=doc_id,
        source="vector" if vector is not None else "keyword",
        vector_score=vector,
        keyword_score=keyword,
        score=vector if vector is not None else keyword,
    )


def test_weighted_fuse_combines_scores_and_deduplicates():
    result = weighted_fuse(
        [make_doc("both", vector=0.8), make_doc("vector", vector=1.0)],
        [make_doc("both", keyword=1.0), make_doc("keyword", keyword=0.5)],
    )

    assert [doc.doc_id for doc in result] == ["both", "vector", "keyword"]
    assert result[0].fusion_score == pytest.approx(0.86)
    assert result[0].source == "hybrid"
    assert result[0].document_id == "document-both"


def test_weighted_fuse_respects_top_n():
    result = weighted_fuse(
        [make_doc("a", vector=1.0), make_doc("b", vector=0.5)], [], top_n=1
    )
    assert len(result) == 1
    assert result[0].doc_id == "a"
