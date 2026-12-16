import pytest, json
from fastapi import HTTPException
from sqlalchemy import text
from backend.health.service import correct, timeline, safe_files
from backend.workflow.turns import start, finish


def test_correction_and_commit(sessions):
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        report = {
            "report": {
                "metrics": [
                    dict(
                        name="TG",
                        value="<1",
                        unit="mmol/L",
                        source={"page": 2, "raw_text": "private"},
                    )
                ]
            }
        }
        db.execute(
            text(
                """INSERT INTO files(file_id,user_id,name,mime_type,size_bytes,expires_at,created_at,status,metadata)
        VALUES('f','a','','',1,'2099-01-01','','ready',:m)"""
            ),
            dict(m=json.dumps(report)),
        )
        assert not timeline(db, "b")
        assert not timeline(db, "a")[0]["comparable"]
        files = [{"file_id": "f"}]
        assert not safe_files(db, "a", files)
        db.execute(text("UPDATE users SET cloud_reports=true WHERE user_id='a'"))
        assert "private" not in str(safe_files(db, "a", files))
        args = (db, "a", "c", "1", "sha")
        assert start(*args) == (0, None)
        finish(*args, 0, "test", {"f": 0}, ["done"], {}, {})
        assert start(*args) == (1, "done")
        with pytest.raises(HTTPException):
            finish(*args, 0, "test", {}, ["again"], {}, {})
        assert db.scalar(text("SELECT count(*) FROM messages")) == 2
        correct(db, "a", "f", 0, 0, "≤2")
        assert timeline(db, "a")[0]["value"] == "≤2"
        assert not db.scalar(text("SELECT count(*) FROM messages"))
        assert start(*args) == (2, None)


def test_numeric_support_and_emergency():
    import asyncio
    from pathlib import Path
    from backend.workflow.nodes import pre_risk_check, route_after_pre_risk
    from backend.agents.answer_agent import grounded_numbers

    evidence = [dict(evidence_id="E1", excerpt="TG <2.3")]
    assert grounded_numbers("TG <2.3 [E1]", evidence)
    assert not grounded_numbers("TG 2.3 [E1]", evidence)
    assert not grounded_numbers("TG 3.1 [E1]", evidence)
    items = Path("eval/wiki_rag/holdout.tsv").read_text().splitlines()
    emergencies = [q.split("\t")[-1] for q in items if q.startswith("emergency")]
    assert len(emergencies) == 5
    for q in emergencies:
        assert (
            route_after_pre_risk(asyncio.run(pre_risk_check({"user_input": q})))
            == "emergency"
        )


def test_health_api_correction_and_ownership(sessions, monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from backend.api import health_routes as routes

    monkeypatch.setattr(routes, "factory", lambda: sessions)
    with sessions.begin() as db:
        report = {
            "report": {
                "report_date": "2025-01-01",
                "metrics": [dict(name="TG", value="1", unit="mmol/L")],
            }
        }
        db.execute(
            text(
                """INSERT INTO files(file_id,user_id,name,mime_type,size_bytes,expires_at,created_at,status,metadata)
        VALUES('f','a','','',1,'2099-01-01','','ready',:m)"""
            ),
            dict(m=json.dumps(report)),
        )
    app = FastAPI()
    app.include_router(routes.router)
    with TestClient(app) as client:
        user = {"user_id": "b"}
        app.dependency_overrides[routes.get_current_user] = lambda: user
        url = "/api/health-records"
        change = dict(metric=0, revision=0, value="2")
        assert client.post(url + "/f", json=change).status_code == 404
        user["user_id"] = "a"
        assert client.post(url + "/f", json=change).status_code == 200
        assert client.post(url + "/f", json=change).status_code == 409
        metric = client.get(url).json()["metrics"][0]
        assert metric["value"] == "2" and metric["comparable"]


def test_context_boundary():
    from backend.workflow.medical_graph import retained_history

    first = {"role": "user", "content": "hello"}
    private = [
        {"role": "user", "metadata": {"file_ids": ["f"]}},
        {"role": "assistant", "content": "private"},
    ]
    last = {"role": "user", "content": "next"}
    assert retained_history([first, *private, last]) == [first, last]
    assert retained_history(
        [first, {"role": "assistant", "metadata": {"reset_context": True}}, last]
    ) == [last]
