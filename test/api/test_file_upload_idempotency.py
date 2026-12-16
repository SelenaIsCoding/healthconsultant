"""Regression tests for idempotent attachment uploads."""

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("bcrypt")

from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.attachments import lifecycle
import backend.api.routes as api_routes


def test_uploading_identical_content_retries_a_failed_file(postgres_url, monkeypatch):
    monkeypatch.setattr(
        lifecycle,
        "put_object",
        lambda name, *_: f"minio://test-files/{name}",
    )
    monkeypatch.setattr(lifecycle, "delete_object", lambda *_: None)
    monkeypatch.setattr(
        lifecycle, "object_uri", lambda name: f"minio://test-files/{name}"
    )
    attempts = []

    def fail_ocr(*_):
        attempts.append(True)
        raise RuntimeError()

    monkeypatch.setattr(lifecycle, "extract_ocr", fail_ocr)

    app = FastAPI()
    app.include_router(api_routes.router)
    with TestClient(app) as client:
        registration = client.post(
            "/api/auth/register",
            json={"username": "uploader", "password": "correct-horse-battery"},
        ).json()
        headers = {"Authorization": f"Bearer {registration['access_token']}"}
        upload = {"file": ("report.pdf", b"%PDF-1.7\nexample", "application/pdf")}

        first = client.post("/api/files", headers=headers, files=upload)
        second = client.post("/api/files", headers=headers, files=upload)

        assert first.status_code == 200
        assert second.status_code == 200
        assert "duplicate" not in second.json()
        assert second.json()["file"]["file_id"] != first.json()["file"]["file_id"]
        assert len(attempts) == 2
        assert len(client.get("/api/files", headers=headers).json()["files"]) == 1


def test_concurrent_reservations_and_cleanup_recovery(postgres_url, monkeypatch):
    import psycopg
    from concurrent.futures import ThreadPoolExecutor
    from backend.db_utils import ensure_user, db_get_file

    ensure_user("synthetic")
    monkeypatch.setattr(lifecycle, "object_uri", lambda name: "minio://test/" + name)

    def reserve(_):
        return lifecycle.reserve("synthetic", "a.pdf", "application/pdf", 100, "a" * 64)

    with ThreadPoolExecutor(max_workers=5) as pool:
        reservations = list(pool.map(reserve, range(5)))
    assert len({r["file_id"] for r, _ in reservations}) == 1
    assert sum(not dup for _, dup in reservations) == 1
    record = reservations[0][0]

    def unavailable(uri):
        raise OSError("offline")

    monkeypatch.setattr(lifecycle, "delete_object", unavailable)
    lifecycle.remove("synthetic", record["file_id"])
    assert db_get_file("synthetic", record["file_id"]) is None
    with psycopg.connect(postgres_url) as db:
        db.execute(
            "UPDATE object_cleanup SET run_after=now() WHERE uri=%s",
            (record["storage_uri"],),
        )
    removed = []
    monkeypatch.setattr(lifecycle, "delete_object", removed.append)
    lifecycle.drain_cleanup()
    lifecycle.drain_cleanup()
    assert removed == [record["storage_uri"]]


def test_failed_database_finalization_compensates_object(postgres_url, monkeypatch):
    from backend.db_utils import ensure_user, db_list_files

    ensure_user("synthetic")
    stored = []
    removed = []
    monkeypatch.setattr(lifecycle, "object_uri", lambda name: "minio://test/" + name)
    monkeypatch.setattr(
        lifecycle, "put_object", lambda name, *_: stored.append("minio://test/" + name)
    )
    monkeypatch.setattr(lifecycle, "delete_object", removed.append)
    monkeypatch.setattr(lifecycle, "parse", lambda *_: ("ready", {}))

    def fail(*_):
        raise RuntimeError("synthetic write failure")

    monkeypatch.setattr(lifecycle, "transition", fail)
    with pytest.raises(RuntimeError, match="synthetic write failure"):
        lifecycle.upload("synthetic", "a.pdf", "application/pdf", b"%PDF-1.7")
    lifecycle.drain_cleanup()
    assert len(stored) == 1 and removed == stored
    assert not db_list_files("synthetic")
