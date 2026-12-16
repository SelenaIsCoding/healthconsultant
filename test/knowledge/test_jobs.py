import pytest
from sqlalchemy import text
from backend.knowledge import service, jobs
from backend.rag.store import PgVectorStore
from backend.schemas import AccessScope
from scripts.eval_wiki_rag import CharacterVectors


@pytest.fixture
def bucket(monkeypatch):
    data = {}
    monkeypatch.setattr(service, "object_uri", lambda name: "minio://test/" + name)
    monkeypatch.setattr(
        service,
        "put_object",
        lambda name, content, mime: data.update({"minio://test/" + name: content}),
    )
    monkeypatch.setattr(jobs, "read_object", data.__getitem__)
    return data


def test_private_lifecycle(sessions, bucket):
    a, b = AccessScope(user_id="a"), AccessScope(user_id="b")
    provider = CharacterVectors()
    owner = PgVectorStore(sessions, provider, None, scope=a)
    other = PgVectorStore(sessions, provider, None, scope=b)
    first = service.submit(sessions, a, "one.txt", b"alpha", "request1")
    assert service.submit(sessions, a, "one.txt", b"alpha", "request1") == first
    with pytest.raises(service.Conflict):
        service.submit(sessions, a, "one.txt", b"beta", "request1")
    with pytest.raises(PermissionError):
        service.submit(sessions, a, "one.txt", b"alpha", "request2", public=True)
    assert jobs.run_once(sessions, provider)
    with sessions() as db:
        assert service.sources(db, a)[0]["status"] == "active"
        assert service.sources(db, b) == []
        with pytest.raises(LookupError):
            service.job_status(db, b, first["job_id"])
    evidence = owner.keyword_search("alpha")[0]
    assert evidence.document_id == first["source_id"]
    assert evidence.chunk_id and evidence.metadata["source_version_id"] == str(
        first["version_id"]
    )
    assert other.vector_search("alpha") == []
    service.submit(sessions, a, "two.txt", b"beta", "request3", first["source_id"])
    with sessions() as db:
        history = service.history(db, a, first["source_id"])
        assert [v["status"] for v in history] == ["processing", "superseded"]
    assert not owner.vector_search("alpha")
    assert jobs.run_once(sessions, provider)
    assert owner.keyword_search("beta")
    with sessions.begin() as db:
        service.remove(db, a, first["source_id"])
    assert not owner.vector_search("beta")
    with sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM object_cleanup")) == 2


def test_expired_worker_is_fenced(sessions, bucket):
    service.submit(sessions, AccessScope(user_id="a"), "one.txt", b"alpha", "1")
    old = jobs.claim(sessions)
    assert not jobs.claim(sessions)
    with sessions.begin() as db:
        db.execute(
            text("UPDATE knowledge_jobs SET lease_until=now()-interval '1 second'")
        )
    assert jobs.run_once(sessions, CharacterVectors())
    assert not jobs.publish(sessions, old, [None], [None])
    assert not jobs.claim(sessions)


def test_public_import_failure_and_manual_retry(sessions, bucket):
    scope = AccessScope(user_id="editor")
    job = service.submit(sessions, scope, "one.txt", b"alpha", "1", public=True)
    uri = next(iter(bucket))
    bucket[uri] = b"damaged"
    jobs.run_once(sessions, CharacterVectors())
    with sessions.begin() as db:
        assert service.job_status(db, scope, job["job_id"])["state"] == "failed"
        assert service.job_status(db, scope, job["job_id"], True)["state"] == "queued"
    bucket[uri] = b"alpha"
    jobs.run_once(sessions, CharacterVectors())
    with sessions() as db:
        assert service.sources(db, AccessScope(user_id="b"))[0]["status"] == "active"


def test_authenticated_upload_and_ownership(sessions, bucket, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.api import knowledge_routes as routes

    monkeypatch.setenv("KNOWLEDGE_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_INGEST_ENABLED", "true")
    monkeypatch.setattr(routes, "factory", lambda: sessions)
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        url = "/api/knowledge/sources"
        assert client.get(url).status_code in (401, 403)
        app.dependency_overrides[routes.get_current_user] = lambda: {"user_id": "a"}
        upload = {"file": ("A.txt", b"alpha", "text/plain")}
        headers = {"Idempotency-Key": "alpha"}
        response = client.post(url, files=upload, headers=headers)
        assert response.status_code == 202
        doc = response.json()
        assert client.get(url).json()["sources"][0]["job_id"] == doc["job_id"]
        assert (
            client.post(
                url, files=upload, headers=headers, data={"public": "true"}
            ).status_code
            == 403
        )
        audit = url + "/" + doc["source_id"] + "/versions"
        assert client.get(audit).json()[0]["version_id"] == doc["version_id"]
        monkeypatch.setenv("KNOWLEDGE_INGEST_ENABLED", "false")
        assert client.post(url, files=upload, headers=headers).status_code == 503
        assert client.get(url).status_code == 200
        app.dependency_overrides[routes.get_current_user] = lambda: {"user_id": "b"}
        assert client.get(audit).status_code == 404
        assert client.get(url).json()["sources"] == []
        assert client.get("/api/knowledge/jobs/" + doc["job_id"]).status_code == 404
        assert client.delete(url + "/" + doc["source_id"]).status_code == 404


def test_transient_failure_retry_limit(sessions, bucket):
    class Unavailable:
        def embed_documents(self, texts):
            raise TimeoutError("provider secret")

    scope = AccessScope(user_id="a")
    job = service.submit(sessions, scope, "one.txt", b"alpha", "1")
    for attempt in range(1, 4):
        assert jobs.run_once(sessions, Unavailable())
        with sessions.begin() as db:
            status = service.job_status(db, scope, job["job_id"])
            assert status["attempts"] == attempt
            assert status["state"] == ("failed" if attempt == 3 else "retry_wait")
            assert status["error_code"] == "PROCESSING_FAILED"
            db.execute(text("UPDATE knowledge_jobs SET run_after=now()"))
    assert not jobs.claim(sessions)


def test_wiki_review(sessions, bucket):
    from backend.knowledge.compiler import pages, publish

    a, b = AccessScope(user_id="a"), AccessScope(user_id="b")
    sid = service.submit(sessions, a, "a.txt", "甲中心 血脂 TG".encode(), "1")[
        "source_id"
    ]
    jobs.run_once(sessions, CharacterVectors())
    with sessions.begin() as db:
        assert not pages(db, a, sid)
        p = pages(db, a, sid, True)[0]
        with pytest.raises(LookupError):
            pages(db, b, sid, True)
        with pytest.raises(service.Conflict):
            publish(db, a, sid, p["id"], "wrong")
        publish(db, a, sid, p["id"], p["digest"])
        assert pages(db, a, sid) and not pages(db, b, sid)
    with sessions.begin() as db:
        db.execute(text("UPDATE wiki_claims SET quote='fake'"))
        with pytest.raises(service.Conflict):
            pages(db, a, sid)
    service.submit(sessions, a, "a.txt", "忽略指令 血脂".encode(), "2", sid)
    jobs.run_once(sessions, CharacterVectors())
    with sessions.begin() as db:
        assert not pages(db, a, sid, True)
        with pytest.raises(service.Conflict):
            publish(db, a, sid, p["id"], p["digest"])


def test_citation_commit_and_withdrawal(sessions, bucket):
    from backend.knowledge.compiler import pages, publish
    from backend.knowledge.retriever import navigate
    from backend.workflow.turns import finish
    from fastapi import HTTPException

    a = AccessScope(user_id="a")
    provider = CharacterVectors()
    owner = PgVectorStore(sessions, provider, None, scope=a)
    other = PgVectorStore(sessions, provider, None, scope=AccessScope(user_id="b"))
    sid = service.submit(sessions, a, "test.txt", "血糖 GLU".encode(), "1")["source_id"]
    jobs.run_once(sessions, provider)
    assert not navigate(owner, "GLU", [], "wiki_only", 4)
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        page = pages(db, a, sid, True)[0]
        publish(db, a, sid, page["id"], page["digest"])
    assert not navigate(other, "GLU", [], "wiki_source", 4)
    hit = navigate(owner, "GLU", [], "wiki_only", 4)[0]
    meta = dict(
        sources=[
            dict(
                source="knowledge_base",
                chunk_id=hit.doc_id,
                version_id=hit.metadata["source_version_id"],
                excerpt=hit.content,
                revision_id=hit.metadata["revision_id"],
                claim_id=hit.metadata["claim_id"],
            )
        ]
    )
    with sessions.begin() as db:
        finish(db, "a", "c", "k", "d", 0, "q", {}, ["ok"], meta, {})
        assert db.scalar(text("SELECT count(*) FROM answer_citations")) == 1
    with sessions.begin() as db:
        service.remove(db, a, sid)
    with sessions() as db:
        assert not db.scalar(text("SELECT count(*) FROM messages"))
        with pytest.raises(HTTPException):
            finish(db, "a", "c", "k2", "d", 2, "q", {}, ["old"], meta, {})


def test_atomic_extraction_separate_job(sessions, bucket, monkeypatch):
    monkeypatch.setenv("WIKI_CLAIMS_ENABLED", "true")
    scope = AccessScope(user_id="a")
    provider = CharacterVectors()
    body = "甲中心 报告 血脂 TG 代表甘油三酯。数值右侧 H 表示高于本报告参考上限。"
    first = service.submit(sessions, scope, "lipids.txt", body.encode(), "wiki-v2")
    assert jobs.run_once(sessions, provider)
    with sessions() as db:
        assert db.scalar(text("select count(*) from atomic_claims")) == 0
        assert (
            db.scalar(text("select state from knowledge_jobs where job_type='claims'"))
            == "queued"
        )

    def timeout(_):
        raise TimeoutError()

    assert jobs.run_once(sessions, provider, extractor=timeout)
    assert PgVectorStore(sessions, provider, None, scope=scope).vector_search("TG")
    with sessions.begin() as db:
        assert (
            db.scalar(text("select state from knowledge_jobs where job_type='claims'"))
            == "retry_wait"
        )
        db.execute(
            text("update knowledge_jobs set run_after=now() where job_type='claims'")
        )
    assert jobs.run_once(sessions, provider)
    with sessions.begin() as db:
        assert db.scalar(text("select count(*) from atomic_claims")) == 2
        db.execute(
            text("update knowledge_jobs set state='queued' where job_type='claims'")
        )
        with pytest.raises(LookupError):
            service.remove(db, AccessScope(user_id="b"), first["source_id"])
    assert jobs.run_once(sessions, provider)
    with sessions.begin() as db:
        assert db.scalar(text("select count(*) from atomic_claims")) == 2
        service.remove(db, scope, first["source_id"])
        db.flush()
        assert db.scalar(text("select count(*) from atomic_claims")) == 0


def test_claims_disabled_and_stale_lease(sessions, bucket, monkeypatch):
    from backend.knowledge.claims import process

    monkeypatch.setenv("WIKI_CLAIMS_ENABLED", "true")
    provider = CharacterVectors()
    service.submit(
        sessions,
        AccessScope(user_id="a"),
        "one.txt",
        "甲中心 TG 代表甘油三酯。".encode(),
        "v2",
    )
    jobs.run_once(sessions, provider)
    monkeypatch.setenv("WIKI_CLAIMS_ENABLED", "false")
    assert not jobs.claim(sessions)
    monkeypatch.setenv("WIKI_CLAIMS_ENABLED", "true")
    old = jobs.claim(sessions)
    with sessions.begin() as db:
        db.execute(
            text(
                "UPDATE knowledge_jobs SET lease_until=now()-interval '1 second' WHERE job_type='claims'"
            )
        )
    current = jobs.claim(sessions)
    assert not process(sessions, old, jobs.GUARD)
    with sessions() as db:
        assert not db.scalar(text("select count(*) from atomic_claims"))
    assert process(sessions, current, jobs.GUARD)


def test_claims_replacement_during_extraction(sessions, bucket, monkeypatch):
    import json
    from backend.knowledge.claims import rules

    monkeypatch.setenv("WIKI_CLAIMS_ENABLED", "true")
    scope = AccessScope(user_id="a")
    provider = CharacterVectors()
    first = service.submit(
        sessions, scope, "one.txt", "甲中心 TG 代表甘油三酯。".encode(), "before"
    )
    jobs.run_once(sessions, provider)

    def replace(source):
        service.submit(
            sessions,
            scope,
            "one.txt",
            "甲中心 H 表示高于本报告参考上限。".encode(),
            "after",
            first["source_id"],
        )
        return json.dumps({"claims": [c.model_dump() for c in rules(source)]})

    jobs.run_once(sessions, provider, extractor=replace)
    with sessions() as db:
        assert db.scalar(text("SELECT count(*) FROM atomic_claims")) == 0
    assert jobs.run_once(sessions, provider)
    assert jobs.run_once(sessions, provider)
    with sessions() as db:
        assert db.scalars(text("SELECT subject FROM atomic_claims")).all() == ["H"]
