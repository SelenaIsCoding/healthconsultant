import os
import uuid
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.rag.database import create_rag_engine
from backend.migrations.runner import upgrade


@pytest.fixture
def empty_engine():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("requires TEST_DATABASE_URL")
    admin = create_rag_engine(url)
    schema = "test_" + uuid.uuid4().hex
    with admin.begin() as db:
        db.exec_driver_sql("CREATE EXTENSION IF NOT EXISTS vector")
        db.exec_driver_sql(f"CREATE SCHEMA {schema}")
    engine = create_engine(
        admin.url, connect_args={"options": f"-csearch_path={schema},public"}
    )
    try:
        yield engine
    finally:
        engine.dispose()
        with admin.begin() as db:
            db.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()


@pytest.fixture
def sessions(empty_engine):
    upgrade(empty_engine)
    with empty_engine.begin() as db:
        db.exec_driver_sql(
            """INSERT INTO users(user_id,created_at,updated_at,role)
          VALUES ('a','','','user'),('b','','','user'),('editor','','','admin')"""
        )
        db.exec_driver_sql(
            """INSERT INTO knowledge_bases(id,name,embedding_model,visibility,owner_user_id)
          VALUES ('ka','A','test','private','a'),('kb','B','test','private','b'),
          ('pub','Public','test','public',NULL)"""
        )
    return sessionmaker(bind=empty_engine)


@pytest.fixture
def skill_client(sessions, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.api import plan_routes, skill_routes
    from backend.api.routes import get_current_user

    app = FastAPI()
    for module in (plan_routes, skill_routes):
        monkeypatch.setattr(module, "factory", lambda: sessions)
        app.include_router(module.router)
    for key in ("AGENT_SKILLS", "SKILL_PLANS", "SKILL_CREATOR"):
        monkeypatch.setenv(key + "_ENABLED", "true")
    identity = {"user_id": "a"}
    app.dependency_overrides[get_current_user] = lambda: identity
    return TestClient(app), identity
