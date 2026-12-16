"""Private file reservations, OCR state transitions and durable object deletion."""

from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

from backend.api.file_service import (
    FileValidationError,
    extract_ocr,
    object_name,
    temporary_upload,
    validate_upload,
)
from backend.db_utils.db_utils import (
    FILE_RETENTION_DAYS,
    get_db_conn,
    new_id,
    now_iso,
    dumps,
    safe_json_loads,
)
from backend.schemas import MAX_ATTACHMENT_COUNT, MAX_TOTAL_ATTACHMENT_SIZE_BYTES
from backend.skills import parse_report_ocr, confirm_report_fields
from backend.storage.minio import (
    put_object,
    delete_object,
    object_uri,
    ObjectStorageError,
)


class FileConflict(Exception):
    pass


@contextmanager
def transaction():
    conn = get_db_conn()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def decode(row):
    row["metadata"] = safe_json_loads(row["metadata"], {})
    return row


def reserve(user_id, name, mime_type, size, digest=""):
    """Serialize quota decisions per user. Commit the intended URI before storing bytes."""
    with transaction() as db:
        db.execute("SELECT user_id FROM users WHERE user_id=? FOR UPDATE", (user_id,))
        now = datetime.now(timezone.utc)
        db.execute(
            "DELETE FROM files WHERE user_id=? AND expires_at<=?", (user_id, now_iso())
        )
        if digest:
            existing = db.execute(
                "SELECT * FROM files WHERE user_id=? AND sha256=? FOR UPDATE",
                (user_id, digest),
            ).fetchone()
            if existing:
                stale = existing["status"] == "pending" and datetime.fromisoformat(
                    existing["created_at"]
                ) < now - timedelta(minutes=30)
                if existing["status"] not in {"failed", "rejected"} and not stale:
                    return decode(existing), True
                db.execute("DELETE FROM files WHERE file_id=?", (existing["file_id"],))
        quota = db.execute(
            "SELECT count(*) AS n,coalesce(sum(size_bytes),0) AS used FROM files WHERE user_id=?",
            (user_id,),
        ).fetchone()
        if (
            quota["n"] >= MAX_ATTACHMENT_COUNT
            or quota["used"] + size > MAX_TOTAL_ATTACHMENT_SIZE_BYTES
        ):
            raise FileValidationError("附件数量或总大小超过限制")
        fid = new_id()
        uri = object_uri(object_name(user_id, fid, mime_type)) if digest else ""
        row = db.execute(
            """INSERT INTO files(file_id,user_id,name,mime_type,size_bytes,storage_uri,
            expires_at,created_at,sha256) VALUES(?,?,?,?,?,?,?,?,?) RETURNING *""",
            (
                fid,
                user_id,
                name[:255],
                mime_type,
                size,
                uri,
                (now + timedelta(days=FILE_RETENTION_DAYS)).isoformat(
                    timespec="seconds"
                ),
                now_iso(),
                digest,
            ),
        ).fetchone()
        return decode(row), False


def drain_cleanup(limit=10):
    """Lease each removal before remote I/O. Crashed leases expire automatically."""
    for _ in range(limit):
        with transaction() as db:
            job = db.execute(
                """UPDATE object_cleanup SET lease_token=gen_random_uuid(),
                run_after=now()+interval '2 minutes',attempts=attempts+1
                WHERE uri=(SELECT uri FROM object_cleanup WHERE run_after<=now()
                ORDER BY run_after LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING uri,lease_token"""
            ).fetchone()
        if not job:
            return
        try:
            delete_object(job["uri"])
        except Exception:
            continue
        with transaction() as db:
            db.execute(
                "DELETE FROM object_cleanup WHERE uri=? AND lease_token=?",
                (job["uri"], job["lease_token"]),
            )


def transition(db, record, status, metadata, error=""):
    row = db.execute(
        """UPDATE files SET status=?,metadata=?,error=?,page_count=?
        WHERE user_id=? AND file_id=? AND status=? AND expires_at>? RETURNING *""",
        (
            status,
            dumps(metadata),
            error,
            len(metadata.get("ocr", {}).get("pages", [])),
            record["user_id"],
            record["file_id"],
            record["status"],
            now_iso(),
        ),
    ).fetchone()
    if not row:
        raise FileConflict("文件已删除、过期或状态已变化")
    if status in {"failed", "rejected"} and row["storage_uri"]:
        db.execute(
            "INSERT INTO object_cleanup(uri) VALUES (?) ON CONFLICT DO NOTHING",
            (row["storage_uri"],),
        )
    return decode(row)


def parse(data, mime):
    with temporary_upload(data, mime) as path:
        ocr = extract_ocr(path, mime)
    report = parse_report_ocr(ocr)
    is_report = bool(report.metrics) or report.report_type != "未知报告"
    needs = report.requires_confirmation if is_report else ocr["requires_confirmation"]
    if not is_report and mime.startswith("image/") and not ocr["text"].strip():
        needs = False
    return ("needs_confirmation" if needs else "ready"), {
        "ocr": ocr,
        "report": report.model_dump(mode="json") if is_report else None,
        "confirmation_fields": (
            [item.model_dump(mode="json") for item in report.confirmation_fields]
            if is_report
            else ocr["low_confidence_blocks"]
        ),
    }


def upload(user_id, name, mime, data):
    record, duplicate = reserve(
        user_id, name, mime, len(data), validate_upload(data, mime)
    )
    if duplicate:
        return record, True
    fid = record["file_id"]
    try:
        put_object(object_name(user_id, fid, mime), data, mime)
    except Exception as exc:
        with transaction() as db:
            transition(db, record, "failed", {}, "上传失败")
        raise ObjectStorageError("上传失败") from exc
    error = ""
    try:
        status, metadata = parse(data, mime)
    except FileValidationError as exc:
        status, metadata, error = "rejected", {}, str(exc)
    except Exception:
        status, metadata, error = "failed", {}, "OCR 处理失败"
    try:
        with transaction() as db:
            row = transition(db, record, status, metadata, error)
    except Exception:
        # A concurrent delete may already have drained its removal before PUT finished.
        with transaction() as db:
            db.execute(
                "DELETE FROM files WHERE file_id=? AND user_id=? AND status='pending'",
                (fid, user_id),
            )
            db.execute(
                """INSERT INTO object_cleanup(uri) SELECT ? WHERE NOT EXISTS
                (SELECT 1 FROM files WHERE file_id=?) ON CONFLICT DO NOTHING""",
                (record["storage_uri"], fid),
            )
        raise
    drain_cleanup()
    return row, False


def confirm(user_id, fid, payload):
    with transaction() as db:
        record = db.execute(
            "SELECT * FROM files WHERE file_id=? AND user_id=? AND expires_at>? FOR UPDATE",
            (fid, user_id, now_iso()),
        ).fetchone()
        if not record:
            raise FileNotFoundError
        if record["status"] != "needs_confirmation":
            raise FileConflict("文件不在待确认状态")
        metadata = decode(record)["metadata"]
        metadata["user_confirmation"] = payload.model_dump(mode="json")
        if payload.accepted and metadata.get("report"):
            metadata["report"] = confirm_report_fields(metadata["report"]).model_dump(
                mode="json"
            )
            metadata["confirmation_fields"] = []
        return transition(
            db,
            record,
            "ready" if payload.accepted else "rejected",
            metadata,
            "" if payload.accepted else "用户拒绝 OCR 结果",
        )


def remove(user_id, fid):
    with transaction() as db:
        if not db.execute(
            "DELETE FROM files WHERE user_id=? AND file_id=?", (user_id, fid)
        ).rowcount:
            raise FileNotFoundError
    drain_cleanup()
