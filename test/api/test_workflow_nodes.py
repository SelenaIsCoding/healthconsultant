"""Tests for LangGraph workflow nodes, routing decisions, and safety paths."""

import asyncio

from backend.skills.dag import TaskTransition
from backend.workflow.memory import update_memory
from backend.schemas import (
    InputType,
    RiskLevel,
    RouterResult,
    SkillResult,
    TaskLabel,
    TaskStatus,
)
from backend.workflow.nodes import (
    parse_input,
    route_after_evidence,
    route_after_input,
    route_after_post_risk,
    route_after_pre_risk,
    route_after_routing,
    route_after_skills,
)


def router(needs_clarification=False, risk_level=RiskLevel.LOW):
    return RouterResult(
        input_type=InputType.NEW_REQUEST,
        primary_label=TaskLabel.MEDICAL_QA,
        task_labels=[TaskLabel.MEDICAL_QA],
        risk_level=risk_level,
        missing_information=["持续时间"] if needs_clarification else [],
        needs_clarification=needs_clarification,
        clarification_question="持续多久了？" if needs_clarification else None,
    )


def test_explicit_workflow_branches():
    assert route_after_input({"permission_denied": True}) == "permission_denied"
    assert route_after_pre_risk({"pre_risk": {"risk_level": "high"}}) == "emergency"
    assert route_after_routing({"route_result": router(True)}) == "clarification"
    assert (
        route_after_routing({"route_result": router(risk_level=RiskLevel.HIGH)})
        == "emergency"
    )
    assert route_after_routing({"route_result": None}) == "task_failure"
    assert route_after_skills({"task_results": {}}) == "task_failure"
    assert (
        route_after_skills(
            {
                "task_results": {
                    "a": SkillResult(
                        task_id="a",
                        skill_name="rag",
                        status=TaskStatus.SUCCEEDED,
                    )
                }
            }
        )
        == "continue"
    )
    assert (
        route_after_evidence({"route_result": router(), "evidences": []})
        == "no_evidence"
    )
    assert route_after_post_risk({"post_risk": {"risk_level": "high"}}) == "emergency"


def test_input_parser_rejects_unowned_or_unconfirmed_attachment():
    async def invoke():
        return await parse_input(
            {
                "user_id": "user-1",
                "user_input": "解释报告",
                "attachments": [
                    {
                        "file_id": "file-1",
                        "user_id": "other-user",
                        "status": "ready",
                    }
                ],
            }
        )

    result = asyncio.run(invoke())
    assert result["permission_denied"] is True
    assert result["branch_reason"] == "attachment_permission_denied"


def test_attachment_turn_never_enters_automatic_long_term_memory(monkeypatch):
    calls = []

    def save_memory(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr("backend.workflow.memory.db_upsert_memory", save_memory)
    asyncio.run(
        update_memory(
            {
                "user_id": "user-1",
                "user_input": "请解释这份报告",
                "assistant_messages": ["白细胞指标偏高"],
                "attachments": [
                    {
                        "file_id": "file-1",
                        "metadata": {"ocr": {"text": "完整上传报告原文"}},
                    }
                ],
            }
        )
    )
    assert calls == []


def test_task_transition_type_remains_available_for_graph_state():
    transition = TaskTransition(task_id="a", status=TaskStatus.RUNNING)
    assert transition.status == TaskStatus.RUNNING
