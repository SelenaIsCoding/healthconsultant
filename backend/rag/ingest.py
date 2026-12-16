"""Explicit, resumable knowledge ingestion: python -m backend.rag.ingest PATH."""

import argparse
import csv
import json
import os
from pathlib import Path

from dotenv import load_dotenv

from .database import (
    RAGDocument,
    create_session_factory,
)
from .model import SiliconFlowEmbeddings
from .preprocess import KnowledgePreprocessor, stable_doc_id
from .store import PgVectorStore


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--manifest", type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    provider = SiliconFlowEmbeddings()
    from backend.migrations.runner import require_current

    factory = create_session_factory()
    require_current(factory.kw["bind"])
    store = PgVectorStore(
        factory,
        provider,
        os.getenv("RAG_KNOWLEDGE_BASE_ID", "medical-default"),
        offline_import=True,
    )
    store.ensure_knowledge_base("Medical knowledge base", provider.model_name)
    preprocessor = KnowledgePreprocessor(provider, chunk_size=700, chunk_overlap=80)
    source_metadata = {}
    if args.manifest:
        with args.manifest.open(encoding="utf-8-sig", newline="") as stream:
            for item in csv.DictReader(stream):
                if item.get("状态", "").startswith("成功") and item.get("本地文件"):
                    source_metadata[Path(item["本地文件"]).name] = {
                        "source_url": item.get("原始链接", ""),
                        "title": item.get("实际说明书标题", ""),
                        "drug_name": item.get("查询名称", ""),
                        "set_id": item.get("SET_ID", ""),
                        "published_date": item.get("发布日期", ""),
                        "jurisdiction": "US",
                    }
    completed, skipped, failures, chunk_count = 0, 0, [], 0
    paths = sorted(
        path
        for path in args.path.rglob("*")
        if path.suffix.lower() in {".pdf", ".txt", ".docx"} and path.is_file()
    )
    for index, path in enumerate(paths, 1):
        source = str(path.resolve())
        document_id = stable_doc_id(source, prefix="document")
        with factory() as session:
            existing = session.get(RAGDocument, document_id)
            if existing and existing.knowledge_base_id != store.knowledge_base_id:
                raise ValueError("Document belongs to a different knowledge base")
            if existing and existing.embedding_status == "completed" and not args.force:
                print(f"[{index}/{len(paths)}] SKIP {path.name}", flush=True)
                skipped += 1
                continue
        print(f"[{index}/{len(paths)}] START {path.name}", flush=True)
        try:
            # Loading each PDF separately bounds memory and commits progress per file.
            if path.suffix.lower() == ".pdf":
                docs = preprocessor.load_pdf_documents(source)
                if not docs:
                    raise ValueError("PDF has no extractable text; OCR is required")
            elif path.suffix.lower() == ".docx":
                docs = preprocessor._extract_paragraph_documents_from_docx(
                    source
                ) + preprocessor._extract_table_documents_from_docx(source)
            else:
                from langchain_core.documents import Document

                docs = [
                    Document(
                        page_content=path.read_text(encoding="utf-8"),
                        metadata={"source": source, "title": path.name},
                    )
                ]
            chunks = []
            for chunk_index, doc in enumerate(preprocessor.split_documents(docs)):
                metadata = {**doc.metadata, **source_metadata.get(path.name, {})}
                chunk_id = stable_doc_id(
                    f"{document_id}:{chunk_index}:{doc.page_content}", prefix="chunk"
                )
                metadata.update({"document_id": document_id, "chunk_id": chunk_id})
                chunks.append(
                    {
                        "chunk_id": chunk_id,
                        "chunk_index": chunk_index,
                        "content": doc.page_content,
                        "page_no": metadata.get("page"),
                        "token_count": len(doc.page_content),
                        "metadata": metadata,
                    }
                )
            print(f"  Embedding {len(chunks)} chunks", flush=True)
            store.replace_document(document_id, source, chunks)
            completed += 1
            chunk_count += len(chunks)
            print(f"  OK {len(chunks)} chunks", flush=True)
        except Exception as exc:
            failures.append(
                {"file": path.name, "error": str(exc).split("\n[SQL:", 1)[0]}
            )
            print(f"  FAILED {type(exc).__name__}: {failures[-1]['error']}", flush=True)
    report = {
        "completed": completed,
        "skipped": skipped,
        "new_chunks": chunk_count,
        "failures": failures,
        "model": provider.model_name,
    }
    report_path = args.path.parent / "embedding_report.json"
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False), flush=True)
    if failures:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
