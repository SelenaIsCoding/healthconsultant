"""Regression checks for PDF page metadata and batched embedding alignment."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from backend.rag.model import SiliconFlowEmbeddings
from backend.rag.preprocess import KnowledgePreprocessor
from backend.rag.store import PgVectorStore


class PDFEmbeddingTests(unittest.TestCase):
    def test_pdf_loader_preserves_source_and_one_based_pages(self):
        pages = [Mock(), Mock(), Mock()]
        for page, text in zip(pages, ["Drug safety information", "", "Warnings\x00"]):
            page.extract_text.return_value = text
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "synthetic.PDF"
            path.touch()
            with patch("pypdf.PdfReader", return_value=SimpleNamespace(pages=pages)):
                documents = KnowledgePreprocessor(None).load_pdf_documents(directory)
        self.assertEqual([doc.metadata["page"] for doc in documents], [1, 3])
        self.assertEqual(documents[0].metadata["source"], str(path.resolve()))
        self.assertEqual(documents[1].page_content, "Warnings")

    def test_batch_embeddings_restore_input_order(self):
        client = Mock()
        client.embeddings.create.side_effect = [
            SimpleNamespace(
                data=[
                    SimpleNamespace(index=i, embedding=[i]) for i in reversed(range(32))
                ]
            ),
            SimpleNamespace(data=[SimpleNamespace(index=0, embedding=[32])]),
        ]
        provider = SiliconFlowEmbeddings.model_construct(client=client)
        vectors = provider.embed_documents([str(i) for i in range(33)])
        self.assertEqual(vectors, [[i] for i in range(33)])
        self.assertEqual(client.embeddings.create.call_count, 2)
        self.assertEqual(provider.embed_documents([]), [])

    def test_incomplete_embedding_response_is_rejected(self):
        client = Mock()
        client.embeddings.create.return_value = SimpleNamespace(data=[])
        provider = SiliconFlowEmbeddings.model_construct(client=client)
        with self.assertRaisesRegex(ValueError, "indices"):
            provider.embed_documents(["synthetic text"])

    def test_store_rejects_missing_vectors_before_opening_transaction(self):
        provider = Mock()
        provider.embed_documents.return_value = []
        factory = Mock()
        store = PgVectorStore(factory, provider, "test-kb")
        with self.assertRaisesRegex(ValueError, "count"):
            store.replace_document(
                "doc", "synthetic.pdf", [{"content": "synthetic text"}]
            )
        factory.begin.assert_not_called()
