"""Tests for authentication security and cross-user resource isolation."""

import pytest

fastapi = pytest.importorskip("fastapi")
pytest.importorskip("bcrypt")

from fastapi import FastAPI
from fastapi.testclient import TestClient

import backend.db_utils.db_utils as database
from backend.core.logging import _RedactingLogger, redact_sensitive
from backend.api.routes import router


@pytest.fixture()
def client(postgres_url):
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as test_client:
        yield test_client, postgres_url


def register(client, username):
    response = client.post(
        "/api/auth/register",
        json={"username": username, "password": "correct-horse-battery"},
    )
    assert response.status_code == 200, response.text
    return response.json()


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_password_and_session_token_are_not_stored_in_plaintext(client):
    test_client, db_path = client
    result = register(test_client, "alice")

    import psycopg

    conn = psycopg.connect(db_path)
    password_hash = conn.execute(
        "SELECT password_hash FROM users WHERE username = 'alice'"
    ).fetchone()[0]
    token_hash = conn.execute("SELECT token_hash FROM auth_sessions").fetchone()[0]
    metadata = conn.execute(
        "SELECT metadata FROM users WHERE username = 'alice'"
    ).fetchone()[0]
    conn.close()

    assert password_hash.startswith("$2")
    assert "correct-horse-battery" not in password_hash
    assert "correct-horse-battery" not in metadata
    assert result["access_token"] != token_hash
    assert result["access_token"] not in token_hash


def test_user_cannot_access_another_users_resources(client):
    test_client, _ = client
    alice = register(test_client, "alice")
    bob = register(test_client, "bob")
    alice_headers = auth(alice["access_token"])
    bob_headers = auth(bob["access_token"])

    bob_conversation = bob["conversation_id"]
    bob_memory = test_client.post(
        "/api/memories",
        headers=bob_headers,
        json={"content": "Bob private medical memory"},
    ).json()["memory"]
    bob_file = test_client.post(
        "/api/files",
        headers=bob_headers,
        json={
            "name": "private-report.pdf",
            "mime_type": "application/pdf",
            "size_bytes": 1024,
        },
    ).json()["file"]

    assert test_client.get(
        f"/api/conversations/{bob_conversation}/messages", headers=alice_headers
    ).status_code == 404
    assert test_client.put(
        f"/api/conversations/{bob_conversation}",
        headers=alice_headers,
        json={"title": "hijacked"},
    ).status_code == 404
    assert test_client.delete(
        f"/api/conversations/{bob_conversation}", headers=alice_headers
    ).status_code == 404
    assert test_client.delete(
        f"/api/memories/{bob_memory['memory_id']}", headers=alice_headers
    ).status_code == 404
    assert test_client.get(
        f"/api/files/{bob_file['file_id']}", headers=alice_headers
    ).status_code == 404
    assert test_client.delete(
        f"/api/files/{bob_file['file_id']}", headers=alice_headers
    ).status_code == 404

    alice_conversations = test_client.get(
        "/api/conversations", headers=alice_headers
    ).json()["conversations"]
    alice_memories = test_client.get("/api/memories", headers=alice_headers).json()[
        "memories"
    ]
    alice_files = test_client.get("/api/files", headers=alice_headers).json()["files"]
    assert bob_conversation not in {item["conversation_id"] for item in alice_conversations}
    assert bob_memory["memory_id"] not in {item["memory_id"] for item in alice_memories}
    assert bob_file["file_id"] not in {item["file_id"] for item in alice_files}


def test_protected_interfaces_require_authentication(client):
    test_client, _ = client
    for path in ("/api/conversations", "/api/memories", "/api/files"):
        assert test_client.get(path).status_code == 401


def test_log_redaction_removes_passwords_tokens_and_agent_report_body():
    secret = "super-secret-value"
    text = redact_sensitive(
        f'password={secret} Authorization: Bearer {secret} "access_token":"{secret}"'
    )
    assert secret not in text

    class CapturingLogger:
        def __init__(self):
            self.messages = []

        def bind(self, **_):
            return self

        def info(self, message, *_, **__):
            self.messages.append(message)

    captured = CapturingLogger()
    safe_logger = _RedactingLogger(captured)
    safe_logger.bind(agent_io=True).info("完整报告：高度敏感的检查正文")
    assert captured.messages == []
