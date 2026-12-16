import pytest
from sqlalchemy.exc import ProgrammingError
from backend.migrations.runner import (
    configured_engine,
    require_current,
    scripts,
    upgrade,
)


def test_upgrade_legacy_quarantines_unknown_origins(empty_engine):
    upgrade(empty_engine, scripts()[:1])
    with empty_engine.begin() as db:
        db.exec_driver_sql(
            "INSERT INTO knowledge_bases(id,name,embedding_model) VALUES ('k','K','e')"
        )
        db.exec_driver_sql(
            """INSERT INTO documents(id,knowledge_base_id,filename,file_path,parse_status,embedding_status,chunk_count)
        VALUES ('doc','k','missing','missing','completed','completed',1)"""
        )
        db.exec_driver_sql(
            """INSERT INTO chunks(id,knowledge_base_id,document_id,chunk_index,content,metadata,embedding)
        VALUES ('old','k','doc',0,'sample','{}',array_fill(1.0::real,ARRAY[1024]))"""
        )
    upgrade(empty_engine)
    assert upgrade(empty_engine) == []
    require_current(empty_engine)
    with empty_engine.connect() as db:
        assert (
            db.exec_driver_sql(
                """SELECT c.id,k.visibility,v.status FROM chunks c
         JOIN knowledge_bases k ON k.id=c.knowledge_base_id JOIN source_versions v ON v.id=c.source_version_id"""
            ).one()
            == ("old", "quarantined", "legacy_unverified")
        )


def test_bad_migration_rolls_back(empty_engine, tmp_path):
    bad = tmp_path / "999_bad.sql"
    bad.write_text(
        "CREATE TABLE transient_table(id INT); SELECT nonexistent_column FROM transient_table"
    )
    with pytest.raises(ProgrammingError):
        upgrade(empty_engine, scripts() + [bad])
    with empty_engine.connect() as db:
        assert db.exec_driver_sql(
            "SELECT to_regclass(current_schema() || '.transient_table'),to_regclass(current_schema() || '.schema_migrations')"
        ).one() == (None, None)
    assert upgrade(empty_engine)


def test_different_databases_rejected(monkeypatch):
    monkeypatch.setenv("APP_DATABASE_URL", "postgresql://localhost/one")
    monkeypatch.setenv("RAG_DATABASE_URL", "postgresql://localhost/two")
    with pytest.raises(ValueError, match="same"):
        configured_engine()


def test_online_initialization_never_imports_or_migrates(empty_engine, monkeypatch):
    from backend.rag import database
    from backend.rag.utils import create_rag_pipeline
    from sqlalchemy.orm import sessionmaker

    monkeypatch.setattr(
        database, "create_session_factory", lambda url: sessionmaker(bind=empty_engine)
    )
    monkeypatch.setenv("RAG_AUTO_INGEST", "true")
    with pytest.raises(RuntimeError, match="migrations upgrade"):
        create_rag_pipeline(object(), object(), data_path="missing")
    upgrade(empty_engine)
    create_rag_pipeline(object(), object(), data_path="missing")
    with empty_engine.connect() as db:
        assert db.exec_driver_sql("SELECT count(*) FROM knowledge_bases").scalar() == 0
