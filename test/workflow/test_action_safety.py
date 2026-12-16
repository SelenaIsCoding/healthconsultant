"""Completion policy regression tests through the action workflow entry points."""

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from backend.schemas import ErrorDetail, SkillResult, TaskLabel, TaskStatus
from backend.workflow.autonomous import decide_next_action, observe_results
from backend.workflow.nodes import route_after_skills


class AnswerDecision:
    async def _aask(self, **kwargs):
        return '{"action":"answer","purpose":"synthetic regression"}'


def result(skill, status=TaskStatus.SUCCEEDED, output=None):
    return SkillResult(
        task_id=skill,
        skill_name=skill,
        status=status,
        output=output,
        error=(
            ErrorDetail(code="SYNTHETIC_FAILURE", message="synthetic failure")
            if status == TaskStatus.FAILED
            else None
        ),
    )


def state_for(skill):
    label = {
        "report_reader": TaskLabel.REPORT_INTERPRETATION,
        "medicine_reader": TaskLabel.MEDICATION_GUIDANCE,
        "mental_support": TaskLabel.MENTAL_SUPPORT,
    }[skill]
    return {
        "user_input": (
            "合成药盒流程测试" if skill == "medicine_reader" else "合成流程测试"
        ),
        "route_result": SimpleNamespace(primary_label=label, task_labels=[label]),
        "attachments": [{"file_id": "synthetic"}] if skill == "report_reader" else [],
        "action_records": [],
    }


@pytest.mark.parametrize(
    "skill", ["report_reader", "medicine_reader", "mental_support"]
)
def test_failed_required_skill_cannot_be_hidden_by_successful_rag(skill):
    state = state_for(skill)
    failed = result(skill, TaskStatus.FAILED)
    rag = result("rag_retrieval", output={})
    state["action_records"] = [
        {
            "skill": r.skill_name,
            "query": state["user_input"],
            "result": r.model_dump(mode="json"),
        }
        for r in [rag, failed]
    ]
    state["task_results"] = {"rag": rag, "required": failed}
    with patch("backend.workflow.autonomous.OpenaiApi", AnswerDecision):
        decision = asyncio.run(decide_next_action(state))
    assert decision["next_action"] == "stop"
    assert asyncio.run(observe_results(state))["next_action"] == "stop"


@pytest.mark.parametrize(
    "skill", ["report_reader", "medicine_reader", "mental_support"]
)
def test_missing_required_skill_is_called_before_answer(skill):
    with patch("backend.workflow.autonomous.OpenaiApi", AnswerDecision):
        decision = asyncio.run(decide_next_action(state_for(skill)))
    assert decision["next_action"] == "call_skill"
    assert decision["decision"]["skill_name"] == skill


@pytest.mark.parametrize(
    "skill,output,expected",
    [
        ("medicine_reader", {"identity_status": "unconfirmed"}, "medicine_unconfirmed"),
        (
            "mental_support",
            {"professional_review": {"status": "pending"}},
            "review_pending",
        ),
    ],
)
def test_successful_call_with_unmet_safety_condition_cannot_answer(
    skill, output, expected
):
    state = state_for(skill)
    r = result(skill, output=output)
    state["action_records"] = [
        {
            "skill": skill,
            "query": state["user_input"],
            "result": r.model_dump(mode="json"),
        }
    ]
    with patch("backend.workflow.autonomous.OpenaiApi", AnswerDecision):
        decision = asyncio.run(decide_next_action(state))
    assert decision["next_action"] == expected


def test_emergency_has_priority_over_failure_and_pending_identity():
    pending = result("medicine_reader", output={"identity_status": "unconfirmed"})
    emergency = result(
        "mental_support", output={"assessment": {"requires_crisis_routing": True}}
    )
    failed = result("report_reader", TaskStatus.FAILED)
    for results in [[pending, failed, emergency], [emergency, failed, pending]]:
        assert (
            route_after_skills(
                {"task_results": {str(i): r for i, r in enumerate(results)}}
            )
            == "emergency"
        )


def test_rewriting_sensitive_query_does_not_bypass_repeat_guard():
    class RewrittenDecision:
        async def _aask(self, **kwargs):
            return '{"action":"call_skill","skill_name":"medicine_reader","query":"changed query","purpose":"synthetic"}'

    state = state_for("medicine_reader")
    state["action_records"] = [
        {"skill": "medicine_reader", "query": state["user_input"], "result": {}}
    ]
    with patch("backend.workflow.autonomous.OpenaiApi", RewrittenDecision):
        decision = asyncio.run(decide_next_action(state))
    assert decision["next_action"] == "stop"


def test_confirmed_required_skill_allows_answer():
    state = state_for("medicine_reader")
    r = result("medicine_reader", output={"identity_status": "confirmed"})
    state["action_records"] = [
        {
            "skill": r.skill_name,
            "query": state["user_input"],
            "result": r.model_dump(mode="json"),
        }
    ]
    with patch("backend.workflow.autonomous.OpenaiApi", AnswerDecision):
        decision = asyncio.run(decide_next_action(state))
    assert decision["next_action"] == "answer"


def test_report_action_records_query_actually_executed():
    from backend.workflow.autonomous import execute_action

    state = state_for("report_reader")
    state["rag_pipeline"] = None
    state["decision"] = {
        "skill_name": "report_reader",
        "query": "model rewritten query",
        "purpose": "synthetic report",
    }
    state["attachments"][0]["metadata"] = {
        "ocr": {"pages": [{"page": 1, "blocks": []}]},
        "report": {"report_type": "synthetic", "metrics": []},
    }
    executed = asyncio.run(execute_action(state))
    record = executed["action_records"][0]
    assert record["query"] == state["user_input"]
    assert record["requested_query"] == "model rewritten query"
    assert record["result"]["status"] == "succeeded"
    assert record["result"]["output"]["reports"][0]["file_id"] == "synthetic"


@pytest.mark.parametrize(
    "skill,output,expected",
    [
        *[
            (name, None, "task_failure")
            for name in ("report_reader", "medicine_reader", "mental_support")
        ],
        (
            "medicine_reader",
            {"identity_status": "unknown"},
            "medicine_identity_unconfirmed",
        ),
        (
            "mental_support",
            {"professional_review": {"status": "pending"}},
            "professional_review_pending",
        ),
        ("medicine_reader", {"severe_adverse_reaction": True}, "emergency_risk"),
    ],
)
def test_compiled_graph_routes_safety_results(skill, output, expected, monkeypatch):
    from backend.schemas import InputType, RiskLevel, RouterResult
    from backend.workflow import medical_graph

    state = state_for(skill)
    label = state["route_result"].primary_label
    state["route_result"] = RouterResult(
        input_type=InputType.NEW_REQUEST,
        primary_label=label,
        task_labels=[label],
        risk_level=RiskLevel.LOW,
    )
    r = (
        result(skill, TaskStatus.FAILED)
        if output is None
        else result(skill, output=output)
    )
    state["action_records"] = [
        {
            "skill": skill,
            "query": state["user_input"],
            "result": r.model_dump(mode="json"),
        }
    ]
    state["task_results"] = {
        skill: r,
        "rag": result("rag_retrieval", output={}),
    }

    async def unchanged(state):
        return {}

    for name in ["parse_input", "pre_risk_check", "route_request", "update_memory"]:
        monkeypatch.setattr(medical_graph, name, unchanged)
    medical_graph.init_medical_graph.cache_clear()
    try:
        with patch("backend.workflow.autonomous.OpenaiApi", AnswerDecision):
            graph = medical_graph.init_medical_graph()
            final = asyncio.run(graph.ainvoke(state))
        assert final["branch_reason"] == expected
        assert final["assistant_messages"][0]
    finally:
        medical_graph.init_medical_graph.cache_clear()
