from fastapi.testclient import TestClient
from backend.app import app
from backend.agents.agent_llm import OpenaiApi
from backend.workflow import medical_graph
from backend.schemas import RouterResult


def test_chat_run_controls_and_replay(postgres_url, monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")

    async def intent(self, *args, **kwargs):
        return RouterResult(
            primary_label="report_interpretation",
            task_labels=["report_interpretation"],
            risk_level="low",
        )

    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    with TestClient(app) as client:
        session = client.post(
            "/api/auth/register",
            json=dict(username="synthetic", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        url = "/api/conversations/" + session["conversation_id"]
        payload = dict(
            request_id="test",
            content="解读报告",
            requested_skills=["official/report-analysis"],
        )
        first = client.post(url + "/messages", json=payload)
        assert first.status_code == 200, first.text
        meta = first.json()["messages"][-1]["metadata"]
        assert meta["skill_status"] == "waiting_input", first.text
        assert meta["run_id"] != meta["skill_run_id"]
        assert (
            client.post(url + "/messages", json=payload).json()["answer"]
            == first.json()["answer"]
        )
        assert (
            client.post(
                url + "/messages", json=dict(payload, requested_skills=[])
            ).status_code
            == 409
        )
        run = client.get(url + "/skill-runs").json()["runs"][0]
        for action in ("pause", "resume", "cancel"):
            r = client.post(
                url + "/skill-runs/" + run["skill_run_id"] + "/actions",
                json=dict(action=action, expected_revision=run["revision"]),
            )
            assert r.status_code == 200, r.text
            run = r.json()


def test_emergency_does_not_require_a_provider_or_available_skill(
    postgres_url, monkeypatch
):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "false")
    with TestClient(app) as client:
        session = client.post(
            "/api/auth/register",
            json=dict(username="emergency-test", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        response = client.post(
            "/api/conversations/" + session["conversation_id"] + "/messages",
            json=dict(
                content="突然胸痛",
                requested_skills=["official/skill-creator"],
                file_ids=["not-available"],
            ),
        )
        assert response.status_code == 200, response.text
        assert response.json()["messages"][-1]["metadata"]["requires_emergency"]


def test_reply_to_pending_question_resumes_but_new_topic_does_not(
    postgres_url, monkeypatch
):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)

    async def intent(self, instruction):
        from json import loads

        text = loads(instruction)["current_user_input"]
        return RouterResult(
            primary_label="report_interpretation",
            task_labels=["report_interpretation"],
            risk_level="low",
            input_type=(
                "clarification_response" if text == "我还没上传" else "new_request"
            ),
        )

    async def ask(self, **kwargs):
        if "candidates" in kwargs["prompt"]:
            return '{"skills":[]}'
        return '{"action":"answer","purpose":"test"}'

    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    with TestClient(app) as client:
        session = client.post(
            "/api/auth/register",
            json=dict(username="resume-test", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        url = "/api/conversations/" + session["conversation_id"]

        def send(content, **fields):
            response = client.post(
                url + "/messages", json=dict(content=content, **fields)
            )
            assert response.status_code == 200, response.text
            return response.json()["messages"][-1]["metadata"]

        first = send("请解读报告", requested_skills=["official/report-analysis"])
        reply = send("我还没上传")
        assert reply["skill_run_id"] == first["skill_run_id"]
        assert reply["selection_source"] == "resume"
        other = send("问个新问题")
        assert other["skill_run_id"] != reply["skill_run_id"]
        assert client.get(url + "/skill-runs").json()["runs"][0]["status"] == "paused"


def test_interview_tracks_questions_across_both_resume_paths(postgres_url, monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("KNOWLEDGE_ENABLED", "false")
    monkeypatch.setattr(medical_graph, "init_rag_pipeline", lambda: None)

    async def intent(self, instruction):
        return RouterResult(
            primary_label="general_chat",
            task_labels=["general_chat"],
            risk_level="low",
            input_type=(
                "clarification_response" if "三天" in instruction else "new_request"
            ),
        )

    async def ask(self, **kwargs):
        return '{"action":"ask_user","purpose":"补充","question_field":"duration"}'

    monkeypatch.setattr(medical_graph.IntentReg, "run", intent)
    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    with TestClient(app) as client:
        session = client.post(
            "/api/auth/register",
            json=dict(username="interview-test", password="synthetic-pass"),
        ).json()
        client.headers["Authorization"] = "Bearer " + session["access_token"]
        url = "/api/conversations/" + session["conversation_id"]

        def send(content, **fields):
            response = client.post(
                url + "/messages", json=dict(content=content, **fields)
            )
            assert response.status_code == 200, response.text
            return client.get(url + "/skill-runs").json()["runs"][0]

        first = send("请帮我梳理情况", requested_skills=["official/symptom-interview"])
        second = send("三天")
        third = send(
            "有些不适",
            skill_run_id=second["skill_run_id"],
            expected_revision=second["revision"],
        )
        assert first["skill_run_id"] == second["skill_run_id"] == third["skill_run_id"]
        assert len({first["question"], second["question"], third["question"]}) == 3
