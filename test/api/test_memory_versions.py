"""HTTP contract for private versioned memories."""

from fastapi import FastAPI
from fastapi.testclient import TestClient


def client():
    from backend.api.memory_routes import memory_router

    app = FastAPI()
    app.include_router(memory_router(lambda: {"user_id": "alice"}))
    return TestClient(app)


def test_rejects_spoofed_identity_and_naive_time():
    with client() as api:
        assert (
            api.post(
                "/api/memories", json={"content": "example", "owner_id": "bob"}
            ).status_code
            == 422
        )
        assert api.get("/api/memories?at=2026-01-01").status_code == 422


def test_requires_version_for_correction():
    with client() as api:
        assert (
            api.post(
                "/api/memories/example/correct",
                json={"request_id": "edit", "value": "new"},
            ).status_code
            == 422
        )


def test_version_lifecycle(postgres_url):
    from backend.api.routes import router

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as api:

        def signup(name):
            res = api.post(
                "/api/auth/register", json={"username": name, "password": "example1234"}
            )
            return {"Authorization": "Bearer " + res.json()["access_token"]}

        a, b = signup("alice"), signup("bob")
        payload = {"request_id": "record", "content": "brief", "predicate": "style"}

        def submit():
            r = api.post("/api/memories", headers=a, json=payload)
            assert r.status_code == 200, r.text
            return r.json()["memory"]

        first = submit()
        path = "/api/memories/" + first["memory_id"]
        assert first["status"] == "pending"
        assert submit()["version_id"] == first["version_id"]
        assert api.get(path, headers=b).status_code == 404
        confirm = {
            "request_id": "confirm",
            "expected_generation": first["generation"],
            "version_id": first["version_id"],
        }
        assert api.post(path + "/confirm", headers=b, json=confirm).status_code == 404
        checked = api.post(path + "/confirm", headers=a, json=confirm).json()["memory"]
        assert checked["status"] == "confirmed"
        assert (
            api.post(
                path + "/confirm", headers=a, json={**confirm, "request_id": "retry"}
            ).status_code
            == 409
        )
        correction = {
            "request_id": "edit",
            "expected_generation": checked["generation"],
            "version_id": checked["version_id"],
            "value": "detailed",
            "confirmed": True,
        }
        assert (
            api.post(path + "/correct", headers=a, json=correction).status_code == 200
        )
        assert api.get(path, headers=a).json()["versions"][0]["value"] == "detailed"
        assert "brief" in [
            v["value"] for v in api.get(path, headers=a).json()["versions"]
        ]
        assert api.delete(path, headers=a).status_code == 200
        assert api.get(path, headers=a).status_code == 404


def test_refuses_invalid_interval_and_unconfirmed_cloud():
    with client() as api:
        for fields in (
            {"valid_from": "2026-01-01T00:00:00Z", "valid_to": "2025-01-01T00:00:00Z"},
            {"cloud": True},
            {"cloud": "true", "confirmed": "yes"},
        ):
            assert (
                api.post(
                    "/api/memories", json={"content": "example", **fields}
                ).status_code
                == 422
            )


def test_append_event(postgres_url):
    from backend.db_utils import ensure_user

    ensure_user("alice")
    with client() as api:
        for i in range(2):
            response = api.post(
                "/api/memories",
                json=dict(
                    content="walk",
                    predicate="exercise",
                    kind="episodic",
                    observed_at=f"2025-01-0{i+1}T00:00:00Z",
                    expected_generation=i,
                    category="habit",
                    tags=["daily"],
                    importance=7,
                ),
            )
            assert response.status_code == 200, response.text
        path = "/api/memories/" + response.json()["memory"]["fact_id"]
        rows = api.get(path).json()["versions"]
        assert len(rows) == 2
        assert [(r["category"], r["tags"], r["importance"]) for r in rows] == [
            ("habit", ["daily"], 7)
        ] * 2


def test_manual_legacy_recall(postgres_url, monkeypatch):
    from backend.db_utils import ensure_user, db_search_memories

    ensure_user("alice")
    monkeypatch.delenv("MEMORY_STRATEGY", raising=False)
    with client() as api:
        data = {"content": "synthetic preference"}
        monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
        assert api.post("/api/memories", json=data).status_code == 409
        monkeypatch.setenv("AGENT_SKILLS_ENABLED", "false")
        item = api.post("/api/memories", json=data).json()["memory"]
        assert [r["memory_id"] for r in db_search_memories("alice", "synthetic")] == [
            item["memory_id"]
        ]
