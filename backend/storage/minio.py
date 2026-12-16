"""MinIO-backed private object storage."""

from __future__ import annotations

import hashlib
import io
import os
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse


class ObjectStorageError(RuntimeError):
    """Raised when object storage is unavailable or incorrectly configured."""


def _settings() -> tuple[str, str, str, str, bool]:
    raw_endpoint = os.getenv("MINIO_ENDPOINT", "localhost:9000").strip()
    parsed = urlparse(
        raw_endpoint if "://" in raw_endpoint else f"http://{raw_endpoint}"
    )
    endpoint = parsed.netloc or parsed.path
    access_key = os.getenv("MINIO_ACCESS_KEY", "").strip()
    secret_key = os.getenv("MINIO_SECRET_KEY", "").strip()
    bucket = os.getenv("MINIO_BUCKET", "healthconsultant-files").strip()
    secure = os.getenv("MINIO_SECURE", str(parsed.scheme == "https")).lower() in {
        "1",
        "true",
        "yes",
    }
    if not endpoint or not access_key or not secret_key or not bucket:
        raise ObjectStorageError(
            "MINIO_ENDPOINT、MINIO_ACCESS_KEY、MINIO_SECRET_KEY 和 MINIO_BUCKET 必须配置"
        )
    return endpoint, access_key, secret_key, bucket, secure


@lru_cache(maxsize=1)
def _client():
    try:
        from minio import Minio
    except ImportError as exc:
        raise ObjectStorageError("MinIO SDK 未安装，请安装 requirements.txt") from exc
    endpoint, access_key, secret_key, _, secure = _settings()
    return Minio(
        endpoint,
        access_key=access_key,
        secret_key=secret_key,
        secure=secure,
    )


def _bucket() -> str:
    return _settings()[3]


def ensure_bucket() -> None:
    client = _client()
    bucket = _bucket()
    if not client.bucket_exists(bucket):
        client.make_bucket(bucket)


def _local_path(uri: str) -> Path:
    directory = os.getenv("LOCAL_ATTACHMENT_DIR")
    key = uri.removeprefix("local://attachments/")
    if not directory or len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
        raise ObjectStorageError(
            "Invalid local attachment or missing storage directory"
        )
    return Path(directory) / key


def object_uri(object_name: str) -> str:
    if os.getenv("LOCAL_ATTACHMENT_DIR") and object_name.startswith("users/"):
        return "local://attachments/" + hashlib.sha256(object_name.encode()).hexdigest()
    return f"minio://{_bucket()}/{object_name.lstrip('/')}"


def put_object(object_name: str, data: bytes, content_type: str) -> str:
    """Store private bytes and return a non-public URI for database persistence."""
    uri = object_uri(object_name)
    if uri.startswith("local://"):
        path = _local_path(uri)
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with path.open("xb") as stream:
                stream.write(data)
        except OSError as exc:
            raise ObjectStorageError("本地附件写入失败") from exc
        return uri
    ensure_bucket()
    object_name = object_name.lstrip("/")
    _client().put_object(
        _bucket(),
        object_name,
        io.BytesIO(data),
        len(data),
        content_type=content_type,
    )
    return object_uri(object_name)


def delete_object(storage_uri: str) -> None:
    if storage_uri and storage_uri.startswith("local://"):
        _local_path(storage_uri).unlink(missing_ok=True)
        return
    if not storage_uri:
        return
    parsed = urlparse(storage_uri)
    if parsed.scheme != "minio" or not parsed.netloc or not parsed.path.lstrip("/"):
        return
    _client().remove_object(parsed.netloc, parsed.path.lstrip("/"))


def read_object(storage_uri: str, max_bytes: int = 10 * 1024 * 1024) -> bytes:
    """Read a private object from the configured bucket with a size limit."""
    if storage_uri.startswith("local://"):
        try:
            with _local_path(storage_uri).open("rb") as stream:
                data = stream.read(max_bytes + 1)
        except OSError as exc:
            raise ObjectStorageError("本地附件读取失败") from exc
        if len(data) > max_bytes:
            raise ObjectStorageError("Object exceeds image size limit")
        return data
    parsed = urlparse(storage_uri)
    if (
        parsed.scheme != "minio"
        or parsed.netloc != _bucket()
        or not parsed.path.lstrip("/")
    ):
        raise ObjectStorageError("Invalid private object URI")
    response = _client().get_object(parsed.netloc, parsed.path.lstrip("/"))
    try:
        data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ObjectStorageError("Object exceeds image size limit")
        return data
    finally:
        response.close()
        response.release_conn()
