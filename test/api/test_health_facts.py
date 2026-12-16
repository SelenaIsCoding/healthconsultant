"""The explicit health confirmation and its waiting chat task commit together."""

from fastapi.testclient import TestClient

from backend.app import app
from backend.agents.agent_llm import OpenaiApi
from backend.workflow import medical_graph
from backend.schemas import RouterResult


def test_confirmed_fact_finishes_its_own_task_once(postgres_url, monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("SKILL_PLANS_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)

    async def intent(self, instruction):
        return RouterResult(
            primary_label="general_chat", task_labels=["general_chat"], risk_level="low"
        )

    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    with TestClient(app) as client:
        session = client.post(
            "/api/auth/register",
            json=dict(username="facts-demo", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        url = "/api/conversations/" + session["conversation_id"]
        result = client.post(
            url + "/messages",
            json=dict(
                content="我喜欢散步，请记录",
                requested_skills=["official/health-profile"],
            ),
        )
        meta = result.json()["messages"][-1]["metadata"]
        assert meta["skill_status"] == "waiting_confirmation"
        body = dict(
            field="preference",
            value="散步",
            skill_run_id=meta["skill_run_id"],
            skill_revision=meta["skill_revision"],
        )
        facts = "/api/health-facts"
        preview = client.post(facts + "/preview", json=body)
        assert preview.status_code == 200, preview.text
        body["preview_digest"] = preview.json()["preview_digest"]
        assert client.get(facts).json() == []
        headers = {"Idempotency-Key": "confirm"}
        assert (
            client.post(
                facts, json=dict(body, value="修改"), headers=headers
            ).status_code
            == 409
        )
        assert client.get(url + "/skill-runs").json()["runs"]
        one = client.post(facts, json=body, headers=headers)
        assert one.status_code == 200, one.text
        assert client.post(facts, json=body, headers=headers).json() == one.json()
        assert not client.get(url + "/skill-runs").json()["runs"]
        assert len(client.get(facts).json()) == 1
