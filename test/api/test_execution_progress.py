"""Public progress is ordered and separate from private model reasoning."""

import asyncio

import pytest

from backend.schemas import RouterResult, TaskLabel
from backend.workflow.nodes import plan_tasks, route_request
from backend.workflow.progress import execution_trace, progress_sink, track_node


def test_node_reports_actual_start_completion_and_failure():
    async def scenario():
        events, trace = [], []
        sink_token = progress_sink.set(events.append)
        trace_token = execution_trace.set(trace)
        try:

            async def succeed(state):
                return {"intent": "medical_qa"}

            async def fail(state):
                raise ValueError("private exception details")

            assert await track_node("route", succeed)({}) == {"intent": "medical_qa"}
            with pytest.raises(ValueError):
                await track_node("skills", fail)({})
        finally:
            progress_sink.reset(sink_token)
            execution_trace.reset(trace_token)
        assert [event["status"] for event in events] == [
            "running",
            "completed",
            "running",
            "failed",
        ]
        assert [event["status"] for event in trace] == ["completed", "failed"]
        assert all(
            set(event) == {"type", "step", "label", "status"} for event in events
        )

    asyncio.run(scenario())


def test_router_keeps_current_question_separate_from_history():
    import json

    class Intent:
        async def run(self, instruction):
            data = json.loads(instruction)
            assert data["current_user_input"] == "我对青霉素过敏，能吃阿莫西林吗？"
            assert data["history_for_reference"] == [{"user": "此前头痛"}]
            return RouterResult(
                risk_level="low",
                primary_label=TaskLabel.MEDICATION_GUIDANCE,
                task_labels=[TaskLabel.MEDICATION_GUIDANCE],
            )

    question = "我对青霉素过敏，能吃阿莫西林吗？"
    result = asyncio.run(
        route_request(
            {
                "user_input": question,
                "agent_history": [{"user": "此前头痛"}, {"user": question}],
                "agents": {"intent": Intent()},
            }
        )
    )
    assert result["intent"] == "medication_guidance"


def test_named_drug_question_does_not_require_package_identification():
    state = {
        "user_input": "我对青霉素过敏，能吃阿莫西林吗？",
        "route_result": RouterResult(
            risk_level="low",
            primary_label=TaskLabel.MEDICATION_GUIDANCE,
            task_labels=[TaskLabel.MEDICATION_GUIDANCE],
        ),
    }
    result = asyncio.run(plan_tasks(state))
    assert [task.task_id for task in result["task_plan"]] == ["retrieve_context"]
    state["user_input"] = "帮我识别药盒上的药"
    result = asyncio.run(plan_tasks(state))
    assert "read_medicine" in [task.task_id for task in result["task_plan"]]


def test_sse_sends_steps_before_answer_without_database(monkeypatch):
    import json
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    import backend.api.routes as routes
    from backend.workflow.progress import publish

    async def fake_send_message(*args):
        publish(
            {
                "type": "progress",
                "step": "route",
                "label": "识别本次咨询意图",
                "status": "running",
            }
        )
        await asyncio.sleep(0.01)
        publish(
            {
                "type": "progress",
                "step": "route",
                "label": "识别本次咨询意图",
                "status": "completed",
            }
        )
        return {
            "answer": "合成回答",
            "messages": [{"role": "assistant", "content": "合成回答", "metadata": {}}],
            "conversations": [],
        }

    monkeypatch.setattr(routes, "check_database", lambda: None)
    monkeypatch.setattr(routes, "db_purge_expired_files", lambda: [])
    monkeypatch.setattr(routes.lifecycle, "drain_cleanup", lambda: None)
    monkeypatch.setattr(routes, "send_message", fake_send_message)
    app = FastAPI()
    app.include_router(routes.router)
    app.dependency_overrides[routes.get_current_user] = lambda: {"user_id": "synthetic"}
    with TestClient(app) as client:
        response = client.post(
            "/api/conversations/synthetic/messages/stream",
            json={"content": "合成问题", "file_ids": []},
        )
    events = [
        json.loads(line[5:])
        for line in response.text.splitlines()
        if line.startswith("data:")
    ]
    types = [event["type"] for event in events]
    assert types[:3] == ["start", "progress", "progress"]
    assert types[-1] == "done"
    assert types.index("delta") > 2


def test_high_medication_risk_and_emergency_are_separate():
    from backend.agents.risk_agent import RiskReg
    from backend.workflow.nodes import route_after_post_risk

    risk = RiskReg()._normalize_risk_result(
        '{"risk_level":"high","requires_emergency":false,"need_medical_attention":true}'
    )
    assert route_after_post_risk({"post_risk": risk}) == "continue"
    risk["requires_emergency"] = True
    assert route_after_post_risk({"post_risk": risk}) == "emergency"
    # Legacy responses lacking the new field still take the conservative path.
    legacy = RiskReg()._normalize_risk_result('{"risk_level":"high"}')
    assert route_after_post_risk({"post_risk": legacy}) == "emergency"


def test_report_warnings_are_marked_as_reference_not_patient_symptoms():
    from backend.schemas import Evidence, EvidenceSource
    from backend.workflow.nodes import post_risk_check

    class Risk:
        async def run(self, instruction, **kwargs):
            assert "reference_evidence_only" in instruction
            assert "current_user_input" in instruction
            return {"risk_level": "medium", "requires_emergency": False}

    result = asyncio.run(
        post_risk_check(
            {
                "user_input": "我有青霉素过敏史，能吃阿莫西林吗？",
                "agents": {"risk": Risk()},
                "evidences": [
                    Evidence(
                        evidence_id="E1",
                        title="Synthetic label",
                        source=EvidenceSource.KNOWLEDGE_BASE,
                        excerpt="Anaphylaxis warning",
                    )
                ],
            }
        )
    )
    assert result["post_risk"]["requires_emergency"] is False
