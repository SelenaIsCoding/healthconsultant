"""A committed response is bound to the authenticated, still-visible run."""

from threading import Event
import asyncio
import pytest
from concurrent.futures import ThreadPoolExecutor
from fastapi.testclient import TestClient
from backend.app import app
from backend.workflow import medical_graph
from backend.agents.agent_llm import OpenaiApi
from backend.schemas import RouterResult


@pytest.mark.parametrize("preempt", [False, True])
def test_inflight_and_revoked_replay(postgres_url, monkeypatch, preempt):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    entered, release = Event(), Event()
    calls = []

    async def intent(self, instruction):
        calls.append(1)
        entered.set()
        await asyncio.wait_for(asyncio.to_thread(release.wait, 6), timeout=7)
        return RouterResult(
            primary_label="report_interpretation",
            task_labels=["report_interpretation"],
            risk_level="low",
        )

    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/register",
            json=dict(username="replay", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + login["access_token"]
        url = "/api/conversations/" + login["conversation_id"] + "/messages"
        sid = "official/report-analysis"
        payload = dict(content="检查报告", request_id="same", requested_skills=[sid])
        with ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(client.post, url, json=payload)
            try:
                assert entered.wait(4)
                second = client.post(url, json=payload)
                assert second.status_code == 202, second.text
                stream = client.post(url + "/stream", json=payload)
                assert (
                    "event: done" in stream.text and "event: delta" not in stream.text
                )
                if preempt:
                    urgent = client.post(url, json={"content": "突然胸痛"})
                    assert urgent.status_code == 200
                    assert urgent.json()["messages"][-1]["metadata"][
                        "requires_emergency"
                    ]
                    assert client.post(url, json=payload).status_code == 409
            finally:
                release.set()
            original = future.result(timeout=5)
        if preempt:
            assert original.status_code == 409
            assert len(client.get(url).json()["messages"]) == 2
            return
        assert original.status_code == 200
        assert (
            original.json()["messages"][-1]["metadata"]["skill_run_id"]
            == second.json()["skill_run_id"]
        )
        assert len(calls) == 1
        assert (
            client.put(
                "/api/skills/" + sid + "/preferences", json={"enabled": False}
            ).status_code
            == 200
        )
        assert client.post(url, json=payload).status_code == 409
        assert len(client.get(url).json()["messages"]) == 2


def test_revoking_auto_matching_preserves_manual_use(postgres_url, monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    sid = "official/report-analysis"

    async def intent(self, instruction):
        return RouterResult(
            primary_label="report_interpretation",
            task_labels=["report_interpretation"],
            risk_level="low",
        )

    async def choose(self, **kwargs):
        return '{"skills":["official/report-analysis"]}'

    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    monkeypatch.setattr(OpenaiApi, "_aask", choose)
    with TestClient(app) as client:
        login = client.post(
            "/api/auth/register",
            json=dict(username="auto-replay", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + login["access_token"]
        path = "/api/conversations/" + login["conversation_id"] + "/messages"
        auto = dict(content="检查报告", request_id="auto")
        original = client.post(path, json=auto)
        assert original.json()["messages"][-1]["metadata"]["selection_source"] == "auto"
        assert (
            client.put(
                "/api/skills/" + sid + "/preferences",
                json=dict(enabled=True, allow_auto=False),
            ).status_code
            == 200
        )
        assert client.post(path, json=auto).status_code == 409
        manual = dict(auto, request_id="manual", requested_skills=[sid])
        assert client.post(path, json=manual).status_code == 200
        assert client.post(path, json=manual).status_code == 200
        assert len(client.get(path).json()["messages"]) == 4
