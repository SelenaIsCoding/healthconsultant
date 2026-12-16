"""Exercise deployment flags and idempotency through the actual HTTP routes."""

import json
from fastapi.testclient import TestClient

from backend.app import app
from backend.workflow import medical_graph
from backend.agents.agent_llm import OpenaiApi
from backend.schemas import RouterResult


def test_flag_rollback_preserves_read_and_cancel(postgres_url, monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "true")
    monkeypatch.setenv("SKILL_PLANS_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)

    async def intent(self, instruction):
        return RouterResult(
            primary_label="general_chat", task_labels=["general_chat"], risk_level="low"
        )

    async def ask(self, **kwargs):
        return '{"action":"answer","purpose":"test"}'

    async def risk(self, *args, **kwargs):
        return {"risk_level": "low", "requires_emergency": False}

    async def answer(self, *args, **kwargs):
        return "你好"

    monkeypatch.setattr(medical_graph.RiskReg, "run", risk)
    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    monkeypatch.setattr(medical_graph.AnswerBot, "run", answer)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/register",
            json=dict(username="rollback", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + login["access_token"]
        url = "/api/conversations/" + login["conversation_id"]
        payload = dict(
            request_id="first",
            content="解读报告",
            requested_skills=["official/report-analysis", "official/visit-preparation"],
        )
        assert client.post(url + "/messages", json=payload).status_code == 200
        run = client.get(url + "/skill-runs").json()["runs"][0]
        monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "false")
        resume = dict(
            content="继续",
            skill_run_id=run["skill_run_id"],
            expected_revision=run["revision"],
        )
        assert client.post(url + "/messages", json=resume).status_code in (409, 422)
        monkeypatch.setenv("AGENT_SKILLS_ENABLED", "false")
        assert not any(client.get("/api/skills").json()["capabilities"].values())
        assert client.get(url + "/skill-runs").json()["runs"] == [run]
        assert client.post(url + "/messages", json=resume).status_code == 409
        stream = client.post(url + "/messages/stream", json=resume)
        events = [
            json.loads(line[5:])
            for line in stream.text.splitlines()
            if line.startswith("data:")
        ]
        assert [e["type"] for e in events] == ["start", "error"]
        assert events[-1]["status"] == 409
        assert (
            client.post(
                url + "/skill-runs/" + run["skill_run_id"] + "/actions",
                json=dict(action="cancel", expected_revision=run["revision"]),
            ).status_code
            == 200
        )
        result = client.post(url + "/messages", json=dict(content="你好")).json()
        assert result["answer"] == "你好"
        assert "skill_run_id" not in result["messages"][-1]["metadata"]
