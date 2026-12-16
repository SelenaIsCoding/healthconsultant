"""Lease-based ingest jobs. No database transaction spans remote I/O."""

import hashlib
import os
import tempfile
import threading
from pathlib import Path
from sqlalchemy import text, select
from backend.knowledge.models import SourceVersion
from backend.rag.database import Chunk, RAGDocument
from backend.storage.minio import read_object


def claims_enabled():
    return os.getenv("WIKI_CLAIMS_ENABLED", "false").lower() == "true"


def claim(factory):
    with factory.begin() as db:
        db.execute(
            text(
                """UPDATE knowledge_jobs SET state='failed', error_code='LEASE_EXHAUSTED'
         WHERE state='running' AND lease_until<=now() AND attempts>=max_attempts"""
            )
        )
        return (
            db.execute(
                text(
                    """UPDATE knowledge_jobs SET state='running',attempts=attempts+1,
            lease_token=gen_random_uuid(),lease_until=now()+interval '120 seconds'
            WHERE id=(SELECT id FROM knowledge_jobs WHERE (job_type='ingest' OR (:enabled AND job_type='claims')) AND attempts<max_attempts AND
            ((state IN ('queued','retry_wait') AND run_after<=now()) OR (state='running' AND lease_until<=now()))
            ORDER BY (job_type='ingest') DESC,run_after,id LIMIT 1 FOR UPDATE SKIP LOCKED)
            RETURNING id,version_id,kb_id,lease_token,job_type"""
                ),
                dict(enabled=claims_enabled()),
            )
            .mappings()
            .first()
        )


GUARD = " id=:id AND lease_token=:lease_token AND state='running' AND lease_until>now()"


def heartbeat(factory, job, done):
    while not done.wait(30):
        with factory.begin() as db:
            if not db.execute(
                text(
                    "UPDATE knowledge_jobs SET lease_until=now()+interval '120 seconds' WHERE "
                    + GUARD
                ),
                dict(job),
            ).rowcount:
                return


def parse_source(data, suffix):
    from backend.rag.preprocess import KnowledgePreprocessor
    from langchain_core.documents import Document

    parser = KnowledgePreprocessor(None, chunk_size=700, chunk_overlap=80)
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / ("source" + suffix)
        path.write_bytes(data)
        if suffix == ".txt":
            docs = [Document(page_content=data.decode("utf-8-sig"))]
        elif suffix == ".pdf":
            from pypdf import PdfReader

            if len(PdfReader(path).pages) > 50:
                raise ValueError("page limit")
            docs = parser.load_pdf_documents(str(path))
        elif suffix == ".docx":
            docs = parser.load_docx_documents(folder)
        else:
            raise ValueError("unsupported format")
        chunks = parser.split_documents(docs)
        if not chunks or len(chunks) > 500:
            raise ValueError("unsupported source length")
        return chunks


def publish(factory, job, chunks, vectors):
    if len(chunks) != len(vectors) or not chunks:
        raise ValueError("invalid batch")
    with factory.begin() as db:
        if not db.scalar(
            text("SELECT id FROM knowledge_bases WHERE id=:kb_id FOR UPDATE"), dict(job)
        ):
            return False
        if not db.execute(
            text(
                "UPDATE knowledge_jobs SET state='succeeded',error_code=NULL WHERE "
                + GUARD
            ),
            dict(job),
        ).rowcount:
            return False
        version = db.get(SourceVersion, job["version_id"], with_for_update=True)
        doc = db.get(RAGDocument, version.document_id)
        if version.status != "processing" or doc.knowledge_base_id != job["kb_id"]:
            raise ValueError("inactive source")
        for i, (chunk, vector) in enumerate(zip(chunks, vectors)):
            ident = hashlib.sha256(f"{version.id}/{i}".encode()).hexdigest()
            page = chunk.metadata.get("page")
            db.add(
                Chunk(
                    id=ident,
                    knowledge_base_id=job["kb_id"],
                    document_id=doc.id,
                    source_version_id=version.id,
                    chunk_index=i,
                    content=chunk.page_content,
                    page_no=page,
                    chunk_metadata={"title": version.title, "page": page},
                    embedding=vector,
                )
            )
        doc.chunk_count = len(chunks)
        doc.parse_status = doc.embedding_status = "completed"
        version.status = "active"
        from backend.knowledge.compiler import compile_version

        db.flush()
        compile_version(db, version.id)
        if claims_enabled():
            db.execute(
                text(
                    """INSERT INTO knowledge_jobs(kb_id,version_id,job_type)
                VALUES(:kb_id,:version_id,'claims') ON CONFLICT DO NOTHING"""
                ),
                dict(job),
            )
    return True


def run_once(factory, provider, *, extractor=None):
    job = claim(factory)
    if not job:
        return False
    done = threading.Event()
    thread = threading.Thread(target=heartbeat, args=(factory, job, done), daemon=True)
    thread.start()
    try:
        if job["job_type"] == "claims":
            from .claims import process

            process(factory, job, GUARD, extractor)
            return True
        with factory() as db:
            v = db.get(SourceVersion, job["version_id"])
            if v is None:
                return True
            uri, digest, suffix = v.object_key, v.content_sha256, v.source_type
        data = read_object(uri)
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("invalid snapshot")
        chunks = parse_source(data, suffix)
        vectors = provider.embed_documents([c.page_content for c in chunks])
        publish(factory, job, chunks, vectors)
    except Exception as exc:
        invalid = isinstance(exc, ValueError)
        with factory.begin() as db:
            db.execute(
                text(
                    """UPDATE knowledge_jobs SET state=CASE WHEN :invalid OR attempts>=max_attempts
                THEN 'failed' ELSE 'retry_wait' END, error_code=:code,run_after=now()+power(2,attempts)*interval '1 second'
                WHERE """
                    + GUARD
                ),
                dict(
                    job,
                    invalid=invalid,
                    code="INVALID_INPUT" if invalid else "PROCESSING_FAILED",
                ),
            )
    finally:
        done.set()
        thread.join(timeout=1)
    return True
