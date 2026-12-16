"""Load, clean, split, and prepare source documents for retrieval indexing."""

import os
import hashlib
from pathlib import Path
from typing import List, Optional

from dotenv import load_dotenv
from docx import Document as DocxDocument
from langchain_core.documents import Document
from langchain_community.document_loaders import DirectoryLoader, TextLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter

load_dotenv()


def stable_doc_id(text: str, prefix: str = "doc") -> str:
    digest = hashlib.md5(text.encode("utf-8")).hexdigest()
    return f"{prefix}::{digest}"


def format_docs(docs) -> str:
    """把检索到的文档拼成可直接注入 AnswerBot 的上下文字符串。"""
    lines = []
    for i, doc in enumerate(docs, 1):
        source = doc.metadata.get("source", "unknown")
        title = doc.metadata.get("title", "")
        content = doc.page_content.strip()
        lines.append(f"[来源{i}] {title or source}\n{content}")
    return "\n\n".join(lines)


class KnowledgePreprocessor:
    """
    支持：
    - .pdf 文档（按页提取并保留页码）
    - .txt 文本文件
    - .docx Word 文档
    - Word 正文段落
    - Word 表格抽取（按表头 + 每行展开成自然语言）
    """

    def __init__(
        self,
        embedding_func,
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
        txt_glob: str = "**/*.txt",
        docx_glob: str = "**/*.docx",
        loader_cls=TextLoader,
    ):
        self.embedding_func = embedding_func
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.txt_glob = txt_glob
        self.docx_glob = docx_glob
        self.loader_cls = loader_cls

    # ========= 基础加载 =========

    def load_txt_documents(self, data_path: str) -> List[Document]:
        loader = DirectoryLoader(
            data_path,
            glob=self.txt_glob,
            loader_cls=self.loader_cls,
            show_progress=True,
            use_multithreading=True,
        )
        docs = loader.load()
        return docs

    def discover_docx_files(self, data_path: str) -> List[str]:
        docx_files = []
        for root, _, files in os.walk(data_path):
            for name in files:
                if name.lower().endswith(".docx"):
                    docx_files.append(os.path.join(root, name))
        return docx_files

    # ========= docx 抽取 =========

    def _clean_text(self, text: str) -> str:
        return " ".join((text or "").replace("\xa0", " ").split()).strip()

    def _extract_paragraph_documents_from_docx(self, file_path: str) -> List[Document]:
        doc = DocxDocument(file_path)
        source = file_path
        title = os.path.basename(file_path)
        docs: List[Document] = []

        for idx, p in enumerate(doc.paragraphs, start=1):
            text = self._clean_text(p.text)
            if not text:
                continue

            docs.append(
                Document(
                    page_content=text,
                    metadata={
                        "source": source,
                        "title": title,
                        "content_type": "paragraph",
                        "paragraph_index": idx,
                    },
                )
            )
        return docs

    def _normalize_table_rows(self, rows: List[List[str]]) -> List[List[str]]:
        """
        处理表格行长不一致的问题，补齐列数。
        """
        if not rows:
            return rows

        max_len = max(len(r) for r in rows)
        normalized = []
        for r in rows:
            new_row = list(r) + [""] * (max_len - len(r))
            normalized.append(new_row)
        return normalized

    def _extract_table_rows(self, table) -> List[List[str]]:
        rows = []
        for row in table.rows:
            cells = [self._clean_text(cell.text) for cell in row.cells]
            # 如果整行都是空，跳过
            if any(cells):
                rows.append(cells)
        return self._normalize_table_rows(rows)

    def _find_table_title(self, doc, table_index: int, fallback_title: str) -> str:
        """
        简化版表格标题策略：
        先用 fallback_title；
        如果你后面想更复杂，可以做“取表格前最近非空段落”。
        """
        return fallback_title

    def _table_to_row_documents(
        self,
        rows: List[List[str]],
        source: str,
        title: str,
        table_index: int,
    ) -> List[Document]:
        """
        把表格转成适合 RAG 的自然语言文本：
        默认首行视为表头。
        """
        docs: List[Document] = []

        if not rows:
            return docs

        if len(rows) == 1:
            # 只有一行时，整行作为一句文本
            row_text = "；".join([c for c in rows[0] if c])
            if row_text:
                docs.append(
                    Document(
                        page_content=f"表格：{title}\n{row_text}",
                        metadata={
                            "source": source,
                            "title": title,
                            "content_type": "table_row",
                            "table_index": table_index,
                            "row_index": 1,
                        },
                    )
                )
            return docs

        headers = rows[0]
        data_rows = rows[1:]

        for row_idx, row in enumerate(data_rows, start=1):
            pairs = []

            for h, v in zip(headers, row):
                h = self._clean_text(h)
                v = self._clean_text(v)
                if not v:
                    continue

                if h:
                    pairs.append(f"{h}：{v}")
                else:
                    pairs.append(v)

            if not pairs:
                continue

            content = f"表格：{title}\n" + "；".join(pairs)

            docs.append(
                Document(
                    page_content=content,
                    metadata={
                        "source": source,
                        "title": title,
                        "content_type": "table_row",
                        "table_index": table_index,
                        "row_index": row_idx,
                    },
                )
            )

        return docs

    def _extract_table_documents_from_docx(self, file_path: str) -> List[Document]:
        doc = DocxDocument(file_path)
        source = file_path
        base_title = os.path.basename(file_path)
        docs: List[Document] = []

        for table_index, table in enumerate(doc.tables, start=1):
            rows = self._extract_table_rows(table)
            if not rows:
                continue

            table_title = self._find_table_title(
                doc=doc,
                table_index=table_index,
                fallback_title=f"{base_title}-表格{table_index}",
            )

            row_docs = self._table_to_row_documents(
                rows=rows,
                source=source,
                title=table_title,
                table_index=table_index,
            )
            docs.extend(row_docs)

        return docs

    def load_docx_documents(self, data_path: str) -> List[Document]:
        docx_files = self.discover_docx_files(data_path)
        all_docs: List[Document] = []

        for file_path in docx_files:
            # 段落
            all_docs.extend(self._extract_paragraph_documents_from_docx(file_path))
            # 表格
            all_docs.extend(self._extract_table_documents_from_docx(file_path))

        return all_docs

    def load_pdf_documents(self, data_path: str) -> List[Document]:
        from pypdf import PdfReader

        documents = []
        source = Path(data_path)
        paths = [source] if source.is_file() else sorted(source.rglob("*"))
        for path in paths:
            if not path.is_file() or path.suffix.lower() != ".pdf":
                continue
            reader = PdfReader(str(path))
            for page_no, page in enumerate(reader.pages, start=1):
                text = (page.extract_text() or "").replace("\x00", "").strip()
                if text:
                    documents.append(
                        Document(
                            page_content=text,
                            metadata={
                                "source": str(path.resolve()),
                                "title": path.name,
                                "page": page_no,
                                "content_type": "pdf_page",
                            },
                        )
                    )
        return documents

    def load_documents(self, data_path: str) -> List[Document]:
        if not os.path.exists(data_path):
            raise FileNotFoundError(f"data_path does not exist: {data_path}")

        txt_docs = self.load_txt_documents(data_path)
        docx_docs = self.load_docx_documents(data_path)

        docs = txt_docs + docx_docs + self.load_pdf_documents(data_path)

        if not docs:
            raise ValueError(f"No documents loaded from {data_path}")
        return docs

    # ========= 切块 / 元数据 =========

    def split_documents(self, docs: List[Document]) -> List[Document]:
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )
        split_docs = splitter.split_documents(docs)

        if not split_docs:
            raise ValueError("split docs is empty")
        return split_docs

    def _normalize_docs_metadata(self, docs: List[Document]) -> List[Document]:
        normalized = []

        for doc in docs:
            content = doc.page_content or ""
            source = doc.metadata.get("source", "unknown")
            title = doc.metadata.get("title") or os.path.basename(source)

            doc.metadata["title"] = title
            doc.metadata["doc_id"] = doc.metadata.get("doc_id") or stable_doc_id(
                f"{title}\n{content}", prefix="chunk"
            )

            normalized.append(doc)

        return normalized

    # ========= PostgreSQL / pgvector 入库 =========

    def ingest(self, data_path: str, store, force: bool = False) -> int:
        """Parse, chunk and persist a directory into a PgVectorStore."""
        docs = self._normalize_docs_metadata(
            self.split_documents(self.load_documents(data_path))
        )
        grouped = {}
        for doc in docs:
            source = str(doc.metadata.get("source", "unknown"))
            grouped.setdefault(source, []).append(doc)

        inserted = 0
        for source, source_docs in grouped.items():
            document_id = stable_doc_id(source, prefix="document")
            rows = []
            for chunk_index, doc in enumerate(source_docs):
                content = doc.page_content or ""
                metadata = dict(doc.metadata)
                chunk_id = stable_doc_id(
                    f"{document_id}:{chunk_index}:{content}", prefix="chunk"
                )
                metadata.update({"chunk_id": chunk_id, "document_id": document_id})
                rows.append(
                    {
                        "chunk_id": chunk_id,
                        "chunk_index": chunk_index,
                        "content": content,
                        "page_no": metadata.get("page") or metadata.get("page_no"),
                        "token_count": len(content),
                        "metadata": metadata,
                    }
                )
            store.replace_document(document_id, source, rows)
            inserted += len(rows)
        return inserted
