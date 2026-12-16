"""PostgreSQL fixtures for API integration tests."""

import os

import pytest


@pytest.fixture()
def postgres_url(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("TEST_DATABASE_URL is required for PostgreSQL API tests")
    monkeypatch.setenv("APP_DATABASE_URL", url)
    monkeypatch.setenv("RAG_DATABASE_URL", url)
    normalized = url.replace("postgresql+psycopg://", "postgresql://", 1)
    from backend.db_utils import init_db

    init_db()
    import psycopg

    with psycopg.connect(normalized, autocommit=True) as connection:
        connection.execute(
            "TRUNCATE auth_sessions, files, messages, agent_session_state, "
            "memories, conversations, users CASCADE"
        )
    yield normalized
