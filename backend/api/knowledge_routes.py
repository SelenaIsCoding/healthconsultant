"""Authenticated knowledge uploads and job status."""

import os
import uuid
import zipfile
from functools import lru_cache
from contextlib import contextmanager
from fastapi import APIRouter, Depends, HTTPException, Header, Query, UploadFile, Form
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from backend.api.routes import get_current_user
from backend.knowledge import service
from backend.migrations.runner import configured_engine
from backend.schemas import AccessScope, MAX_ATTACHMENT_SIZE_BYTES


@lru_cache(maxsize=1)
def factory():
    return sessionmaker(bind=configured_engine())


def access(user=Depends(get_current_user)):
    if os.getenv("KNOWLEDGE_ENABLED", "false").lower() != "true":
        raise HTTPException(404, "知识库尚未启用")
    return AccessScope(user_id=user["user_id"])


router = APIRouter(prefix="/api/knowledge")


@contextmanager
def translate():
    try:
        yield
    except PermissionError as exc:
        raise HTTPException(403, "没有维护权限") from exc
    except LookupError as exc:
        raise HTTPException(404, "资料不存在") from exc
    except service.Conflict as exc:
        raise HTTPException(409, "请求冲突，请刷新后重试") from exc
    except (ValueError, zipfile.BadZipFile) as exc:
        raise HTTPException(422, "请检查文件格式和大小") from exc


@router.get("/sources")
def sources(
    scope=Depends(access),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    with factory()() as db:
        return {
            "sources": service.sources(db, scope, offset, limit),
            "admin": db.scalar(
                text("SELECT role FROM users WHERE user_id=:u"), {"u": scope.user_id}
            )
            == "admin",
        }


def require_ingest():
    if not service.ingest_enabled():
        raise HTTPException(503, "知识入库已暂停")


def submit(scope, file, key, source_id=None, public=False):
    require_ingest()
    data = file.file.read(MAX_ATTACHMENT_SIZE_BYTES + 1)
    if len(data) > MAX_ATTACHMENT_SIZE_BYTES:
        raise HTTPException(413, "文件过大")
    with translate():
        return service.submit(
            factory(), scope, file.filename or "", data, key, source_id, public
        )


@router.post("/sources", status_code=202)
def upload(
    file: UploadFile,
    public: bool = Form(False),
    key: str = Header(alias="Idempotency-Key"),
    scope=Depends(access),
):
    return submit(scope, file, key, public=public)


@router.post("/sources/{source_id}/versions", status_code=202)
def replace(
    source_id: str,
    file: UploadFile,
    key: str = Header(alias="Idempotency-Key"),
    scope=Depends(access),
):
    return submit(scope, file, key, source_id)


@router.delete("/sources/{source_id}", status_code=202)
def remove(source_id: str, scope=Depends(access)):
    with translate(), factory().begin() as db:
        service.remove(db, scope, source_id)
        return {"status": "deleting"}


@router.get("/jobs/{job_id}")
def job(job_id: uuid.UUID, scope=Depends(access)):
    with translate(), factory()() as db:
        return service.job_status(db, scope, job_id)


@router.post("/jobs/{job_id}/retry")
def retry(job_id: uuid.UUID, scope=Depends(access)):
    require_ingest()
    with translate(), factory().begin() as db:
        return service.job_status(db, scope, job_id, True)


@router.get("/sources/{source_id}/versions")
def versions(
    source_id: str,
    scope=Depends(access),
    offset: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
):
    with translate(), factory()() as db:
        return service.history(db, scope, source_id, offset, limit)


@router.get("/sources/{source_id}/wiki")
def wiki(source_id: str, review: bool = False, scope=Depends(access)):
    from backend.knowledge.compiler import pages

    with translate(), factory().begin() as db:
        return pages(db, scope, source_id, review)


@router.post("/sources/{source_id}/wiki/{revision}")
def publish_page(
    source_id: str, revision: uuid.UUID, digest: str, scope=Depends(access)
):
    from backend.knowledge.compiler import publish

    require_ingest()
    with translate(), factory().begin() as db:
        return publish(db, scope, source_id, revision, digest)
