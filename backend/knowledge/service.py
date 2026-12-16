"""Source operations. All external callers supply a server-resolved identity."""

import hashlib
import io
import uuid
import zipfile
from pathlib import Path

from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert

from backend.knowledge.models import SourceVersion
from backend.knowledge.repositories import require_write, visible_kbs
from backend.rag.database import KnowledgeBase, RAGDocument
from backend.schemas import MAX_ATTACHMENT_SIZE_BYTES
from backend.storage.minio import object_uri, put_object


def ingest_enabled():
    import os

    return (
        os.getenv("KNOWLEDGE_ENABLED", "false").lower() == "true"
        and os.getenv("KNOWLEDGE_INGEST_ENABLED", "true").lower() == "true"
    )


class Conflict(Exception):
    pass


def validate_source(name, data):
    suffix = Path(name).suffix.lower()
    if (
        not data
        or len(data) > MAX_ATTACHMENT_SIZE_BYTES
        or suffix not in (".txt", ".pdf", ".docx")
    ):
        raise ValueError("请上传有效的 TXT、PDF 或 DOCX 文件")
    if suffix == ".txt":
        data.decode("utf-8-sig")
        if b"\0" in data:
            raise ValueError("Invalid text")
    if suffix == ".pdf" and not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF")
    if suffix == ".docx":
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if (
                "word/document.xml" not in archive.namelist()
                or sum(i.file_size for i in archive.infolist()) > 50_000_000
            ):
                raise ValueError("Invalid DOCX")
    return suffix


def destination(db, scope, public, source_id):
    if source_id:
        kb = db.scalar(
            select(RAGDocument.knowledge_base_id).where(
                RAGDocument.id == source_id,
                RAGDocument.knowledge_base_id.in_(visible_kbs(scope)),
            )
        )
        if not kb:
            raise LookupError
    else:
        if (
            public
            and db.scalar(
                text("SELECT role FROM users WHERE user_id=:u"), {"u": scope.user_id}
            )
            != "admin"
        ):
            raise PermissionError
        kb = (
            "shared-materials"
            if public
            else hashlib.sha256(("owner:" + scope.user_id).encode()).hexdigest()
        )
        db.execute(
            insert(KnowledgeBase)
            .values(
                id=kb,
                name="公共资料" if public else "个人资料",
                embedding_model="BAAI/bge-m3",
                owner_user_id=None if public else scope.user_id,
                visibility="public" if public else "private",
            )
            .on_conflict_do_nothing()
        )
    require_write(db, kb, scope)
    return kb


def submit(factory, scope, name, data, key, source_id=None, public=False):
    name = Path(name).name
    if not key or len(key) > 128 or len(name) > 255:
        raise ValueError("Invalid request")
    suffix = validate_source(name, data)
    digest = hashlib.sha256(data).hexdigest()
    fingerprint = f"{source_id or 'new'}:{digest}:{suffix}"
    version = uuid.uuid4()
    obj = f"knowledge/{version.hex}{suffix}"
    with factory.begin() as db:
        kb = destination(db, scope, public, source_id)
        prior = lookup(db, kb, key, fingerprint)
        if prior:
            return prior
        uri = object_uri(obj)
        db.execute(
            text(
                "INSERT INTO object_cleanup(uri,run_after) VALUES(:uri,now()+interval '1 hour')"
            ),
            {"uri": uri},
        )
    # Uncommitted uploads are collected by the same durable deletion queue as reports.
    put_object(obj, data, "application/octet-stream")
    with factory.begin() as db:
        require_write(db, kb, scope)
        prior = lookup(db, kb, key, fingerprint)
        if prior:
            return prior
        doc_id = source_id or uuid.uuid4().hex
        if source_id:
            doc = db.scalar(
                select(RAGDocument)
                .where(RAGDocument.id == source_id, RAGDocument.knowledge_base_id == kb)
                .with_for_update()
            )
            if not doc:
                raise LookupError
        else:
            doc = RAGDocument(
                id=doc_id, knowledge_base_id=kb, filename=name, file_path=uri
            )
            db.add(doc)
            db.flush()
        latest = db.scalar(
            select(SourceVersion)
            .where(SourceVersion.document_id == doc_id)
            .order_by(SourceVersion.version_no.desc())
            .limit(1)
        )
        if latest and latest.status in ("processing", "active"):
            latest.status = "superseded"
            db.execute(
                text(
                    "UPDATE knowledge_jobs SET state='cancelled' WHERE version_id=:v AND state NOT IN ('succeeded','cancelled')"
                ),
                {"v": latest.id},
            )
        doc.filename, doc.file_path, doc.file_size, doc.file_type = (
            name,
            uri,
            len(data),
            suffix,
        )
        doc.parse_status = doc.embedding_status = "pending"
        doc.chunk_count = 0
        if not db.execute(
            text(
                "DELETE FROM object_cleanup WHERE uri=:uri AND lease_token IS NULL AND run_after>now()"
            ),
            {"uri": uri},
        ).rowcount:
            raise Conflict
        db.add(
            SourceVersion(
                id=version,
                document_id=doc_id,
                version_no=latest.version_no + 1 if latest else 1,
                content_sha256=digest,
                object_key=uri,
                title=name,
                source_type=suffix,
                status="processing",
                parser_version="v1",
            )
        )
        db.flush()
        job = db.scalar(
            text(
                "INSERT INTO knowledge_jobs(kb_id,version_id,job_type) VALUES(:kb,:v,'ingest') RETURNING id"
            ),
            {"kb": kb, "v": version},
        )
        db.execute(
            text("INSERT INTO source_ingestions VALUES(:kb,:key,:digest,:j)"),
            {"kb": kb, "key": key, "digest": fingerprint, "j": job},
        )
        return dict(source_id=doc_id, version_id=version, job_id=job)


def lookup(db, kb, key, digest):
    row = (
        db.execute(
            text(
                """SELECT s.digest,v.document_id AS source_id,j.version_id,j.id AS job_id
        FROM source_ingestions s JOIN knowledge_jobs j ON j.id=s.job_id JOIN source_versions v ON v.id=j.version_id
        WHERE s.kb_id=:kb AND s.request_key=:key"""
            ),
            {"kb": kb, "key": key},
        )
        .mappings()
        .first()
    )
    if not row:
        return None
    if row["digest"] != digest:
        raise Conflict
    return {k: v for k, v in row.items() if k != "digest"}


def sources(db, scope, offset=0, limit=20):
    visible = visible_kbs(scope).subquery()
    sql = (
        select(
            SourceVersion.document_id.label("source_id"),
            SourceVersion.id.label("version_id"),
            SourceVersion.version_no,
            SourceVersion.title,
            SourceVersion.status,
            KnowledgeBase.visibility,
        )
        .join(RAGDocument, RAGDocument.id == SourceVersion.document_id)
        .join(KnowledgeBase, KnowledgeBase.id == RAGDocument.knowledge_base_id)
        .join(visible, visible.c.id == KnowledgeBase.id)
        .where(SourceVersion.status.in_(["active", "processing"]))
        .order_by(SourceVersion.created_at.desc(), SourceVersion.id)
        .offset(offset)
        .limit(limit)
    )
    rows = [dict(r) for r in db.execute(sql).mappings()]
    for row in rows:
        job = (
            db.execute(
                text(
                    "SELECT id AS job_id,state,error_code FROM knowledge_jobs WHERE version_id=:v AND job_type='ingest'"
                ),
                {"v": row["version_id"]},
            )
            .mappings()
            .first()
        )
        if job:
            row.update(job)
    return rows


def job_status(db, scope, job_id, retry=False):
    row = (
        db.execute(
            text(
                """SELECT j.id,j.kb_id,j.state,j.attempts,j.error_code,j.job_type FROM knowledge_jobs j
        JOIN knowledge_bases k ON j.kb_id=k.id WHERE j.id=:id AND
        (k.visibility='public' OR (k.visibility='private' AND k.owner_user_id=:uid))"""
            ),
            {"id": job_id, "uid": scope.user_id},
        )
        .mappings()
        .first()
    )
    if not row:
        raise LookupError
    if retry:
        require_write(db, row["kb_id"], scope)
        if not db.execute(
            text(
                """UPDATE knowledge_jobs SET state='queued',attempts=0,error_code=NULL,run_after=now()
            WHERE id=:id AND state='failed'"""
            ),
            {"id": job_id},
        ).rowcount:
            raise Conflict
        return job_status(db, scope, job_id)
    return dict(row)


def remove(db, scope, source_id):
    kb = destination(db, scope, False, source_id)
    doc = db.scalar(
        select(RAGDocument)
        .where(RAGDocument.id == source_id, RAGDocument.knowledge_base_id == kb)
        .with_for_update()
    )
    if not doc:
        raise LookupError
    db.delete(doc)


def history(db, scope, source_id, offset=0, limit=20):
    destination(db, scope, False, source_id)
    versions = (
        select(
            SourceVersion.id.label("version_id"),
            SourceVersion.version_no,
            SourceVersion.title,
            SourceVersion.status,
            SourceVersion.created_at,
            SourceVersion.content_sha256,
        )
        .where(SourceVersion.document_id == source_id)
        .order_by(SourceVersion.version_no.desc())
        .offset(offset)
        .limit(limit)
    )
    return [dict(row) for row in db.execute(versions).mappings()]
