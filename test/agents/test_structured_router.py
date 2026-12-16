"""Tests for structured intent and risk agent routing outputs."""

import pytest
from pydantic import ValidationError

from backend.agents.intent_agent import IntentReg
from backend.workflow.graph_nodes import route_after_risk
from backend.schemas import InputType, RiskLevel, TaskLabel


def test_router_normalizes_multi_label_result():
    result = IntentReg()._normalize_result(
        {
            "input_type": "new_request",
            "primary_label": "symptom_triage",
            "task_labels": ["symptom_triage", "medication_guidance"],
            "risk_level": "medium",
            "missing_information": ["症状开始时间"],
            "needs_clarification": True,
            "clarification_question": "症状是什么时候开始的？",
        }
    )

    assert result.input_type == InputType.NEW_REQUEST
    assert result.primary_label == TaskLabel.SYMPTOM_TRIAGE
    assert result.task_labels == [
        TaskLabel.SYMPTOM_TRIAGE,
        TaskLabel.MEDICATION_GUIDANCE,
    ]
    assert result.missing_information == ["症状开始时间"]
    assert result.needs_clarification is True


def test_router_does_not_clarify_without_critical_missing_information():
    result = IntentReg()._normalize_result(
        {
            "primary_label": "medical_qa",
            "task_labels": ["medical_qa"],
            "risk_level": "low",
            "missing_information": [],
            "needs_clarification": True,
            "clarification_question": "请补充年龄？",
        }
    )

    assert result.needs_clarification is False
    assert result.clarification_question is None


def test_high_risk_never_waits_for_clarification():
    result = IntentReg()._normalize_result(
        {
            "primary_label": "symptom_triage",
            "task_labels": ["symptom_triage"],
            "risk_level": "high",
            "missing_information": ["持续时间"],
            "needs_clarification": True,
            "clarification_question": "持续多久了？",
        }
    )

    assert result.risk_level == RiskLevel.HIGH
    assert result.needs_clarification is False
    assert (
        route_after_risk({"route_result": result, "risk": {"risk_level": "high"}})
        == "high_risk"
    )


def test_router_contract_rejects_clarification_without_missing_information():
    with pytest.raises(ValidationError, match="missing_information"):
        from backend.schemas import RouterResult

        RouterResult(
            primary_label="medical_qa",
            task_labels=["medical_qa"],
            risk_level="low",
            needs_clarification=True,
            clarification_question="请补充信息？",
        )
