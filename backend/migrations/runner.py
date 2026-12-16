"""Transactional PostgreSQL migrations shared by application and retrieval."""

import hashlib
import os
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import make_url

from backend.rag.database import DEFAULT_EMBEDDING_DIMENSION, create_rag_engine


def configured_engine():
    app = os.getenv("APP_DATABASE_URL") or os.getenv("RAG_DATABASE_URL")
    rag = os.getenv("RAG_DATABASE_URL") or app
    if not app:
        raise ValueError("Missing database configuration")

    def target(url):
        parsed = make_url(url)
        if parsed.get_backend_name() != "postgresql":
            raise ValueError("PostgreSQL required")
        return parsed.host, parsed.port or 5432, parsed.database, parsed.query

    if target(app) != target(rag):
        raise ValueError(
            "Knowledge requires the same application and retrieval database"
        )
    return create_rag_engine(app)


def scripts():
    return sorted(Path(__file__).parent.glob("[0-9]*.sql"))


def statements(path):
    sql = path.read_text().replace("__DIM__", str(DEFAULT_EMBEDDING_DIMENSION))
    return sql, hashlib.sha256(sql.encode()).hexdigest()


def upgrade(engine, paths=None):
    applied = []
    with engine.begin() as db:
        db.execute(text("SELECT pg_advisory_xact_lock(72614001)"))
        db.exec_driver_sql(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
            version text PRIMARY KEY, checksum text NOT NULL, applied_at timestamptz DEFAULT now())"""
        )
        current = dict(
            db.exec_driver_sql("SELECT version,checksum FROM schema_migrations").all()
        )
        files = scripts() if paths is None else paths
        if sorted(current) != [p.name for p in files[: len(current)]]:
            raise RuntimeError("Unexpected migration history")
        for path in files:
            sql, digest = statements(path)
            if path.name in current:
                if current[path.name] != digest:
                    raise RuntimeError("Migration checksum changed: " + path.name)
                continue
            db.exec_driver_sql(sql, execution_options={"no_parameters": True})
            db.execute(
                text("INSERT INTO schema_migrations(version,checksum) VALUES (:v,:c)"),
                {"v": path.name, "c": digest},
            )
            applied.append(path.name)
        dim = db.scalar(
            text(
                "SELECT atttypmod FROM pg_attribute WHERE attrelid='chunks'::regclass AND attname='embedding'"
            )
        )
        if dim != DEFAULT_EMBEDDING_DIMENSION:
            raise RuntimeError("Embedding dimension mismatch")
    return applied


def require_current(engine):
    with engine.connect() as db:
        if not db.scalar(
            text(
                "SELECT to_regclass(quote_ident(current_schema()) || '.schema_migrations')"
            )
        ):
            raise RuntimeError("Run python -m backend.migrations upgrade")
        history = dict(
            db.exec_driver_sql("SELECT version,checksum FROM schema_migrations").all()
        )
        if history != {p.name: statements(p)[1] for p in scripts()}:
            raise RuntimeError("Run python -m backend.migrations upgrade")
