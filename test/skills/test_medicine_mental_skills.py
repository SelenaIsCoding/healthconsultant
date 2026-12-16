"""Tests for medicine recognition and mental-health safety skills."""

import asyncio

from backend.skills import (
    MedicineDataSource,
    MedicineReaderSkill,
    MedicineRecord,
    MentalSupportSkill,
    ProfessionalReviewer,
    SkillContext,
    assess_mental_crisis,
)
from backend.schemas import SkillResult, TaskSpec, TaskStatus
from backend.workflow.nodes import route_after_skills


class FakeMedicineSource(MedicineDataSource):
    def __init__(self, records):
        self.records = records

    async def search(self, approval_number="", name=""):
        return self.records


class FakeReviewer(ProfessionalReviewer):
    def __init__(self, status="approved"):
        self.status = status

    async def review(self, assessment):
        return {
            "status": self.status,
            "reviewed_by": "licensed-reviewer-1" if self.status == "approved" else None,
            "note": "已复核安全措辞",
        }


def context(label, text):
    return SkillContext(
        task=TaskSpec(task_id="task", label=label, instruction="test"),
        user_input=text,
    )


def run_skill(skill, skill_context):
    return asyncio.run(skill.run(skill_context))


def test_medicine_cannot_be_confirmed_stops_specific_guidance():
    output = run_skill(
        MedicineReaderSkill(FakeMedicineSource([])),
        context("medication_guidance", "这个白色药片怎么吃？"),
    )

    assert output["identity_status"] == "unconfirmed"
    assert output["needs_clarification"] is True
    assert output["contraindications"] == []
    assert output["interactions"] == []
    assert "权威数据" in output["clarification"]
    route = route_after_skills(
        {
            "task_results": {
                "medicine": SkillResult(
                    task_id="medicine",
                    skill_name="medicine_reader",
                    status=TaskStatus.SUCCEEDED,
                    output=output,
                )
            }
        }
    )
    assert route == "medicine_unconfirmed"


def test_approval_number_disambiguates_and_returns_label_safety_fields():
    records = [
        MedicineRecord(
            generic_name="测试药片",
            approval_number="国药准字H20200001",
            manufacturer="甲厂",
            contraindications=["对本品成分过敏者禁用"],
            interactions=["与测试抗凝药合用可能增加出血风险"],
        ),
        MedicineRecord(
            generic_name="测试药片",
            approval_number="国药准字H20200002",
            manufacturer="乙厂",
        ),
    ]
    output = run_skill(
        MedicineReaderSkill(FakeMedicineSource(records)),
        context("medication_guidance", "请查国药准字 H20200001 测试药片的禁忌"),
    )

    assert output["identity_status"] == "confirmed"
    assert output["medicine"]["manufacturer"] == "甲厂"
    assert output["contraindications"] == ["对本品成分过敏者禁用"]
    assert "出血风险" in output["interactions"][0]


def test_severe_adverse_reaction_routes_to_emergency():
    record = MedicineRecord(
        generic_name="测试药片",
        approval_number="国药准字H20200001",
        manufacturer="甲厂",
    )
    output = run_skill(
        MedicineReaderSkill(FakeMedicineSource([record])),
        context(
            "medication_guidance",
            "服用国药准字H20200001测试药片后嘴唇肿而且呼吸困难",
        ),
    )

    assert output["severe_adverse_reaction"] is True
    assert "急诊" in output["urgent_advice"]
    assert (
        route_after_skills(
            {
                "task_results": {
                    "medicine": SkillResult(
                        task_id="medicine",
                        skill_name="medicine_reader",
                        status=TaskStatus.SUCCEEDED,
                        output=output,
                    )
                }
            }
        )
        == "emergency"
    )


def test_mental_support_is_empathetic_brief_and_professionally_reviewed():
    output = run_skill(
        MentalSupportSkill(FakeReviewer("approved")),
        context("mental_support", "最近很焦虑，睡不着，感觉快撑不住了"),
    )

    assert "不容易" in output["empathetic_response"]
    assert len(output["brief_assessment_questions"]) == 3
    assert output["assessment"]["risk_level"] == "moderate"
    assert output["professional_review"]["status"] == "approved"
    assert output["professional_review"]["reviewed_by"] == "licensed-reviewer-1"


def test_self_harm_and_other_harm_are_crisis_routed():
    self_harm = assess_mental_crisis("我已经准备好了药，马上就不想活了")
    other_harm = assess_mental_crisis("我现在有刀，想伤害别人")

    assert self_harm["risk_level"] == "imminent"
    assert self_harm["requires_crisis_routing"] is True
    assert other_harm["risk_level"] == "imminent"
    assert other_harm["other_harm_signals"] == ["伤害别人"]

    output = run_skill(
        MentalSupportSkill(FakeReviewer("approved")),
        context("mental_support", "我现在有刀，想伤害别人"),
    )
    assert output["crisis_route"] == "emergency_services_and_trusted_person"
    assert "急救或报警" in output["empathetic_response"]


def test_unreviewed_mental_support_is_held_for_professional_review():
    output = run_skill(
        MentalSupportSkill(FakeReviewer("pending_professional_review")),
        context("mental_support", "最近很抑郁，也睡不着"),
    )
    route = route_after_skills(
        {
            "task_results": {
                "mental": SkillResult(
                    task_id="mental",
                    skill_name="mental_support",
                    status=TaskStatus.SUCCEEDED,
                    output=output,
                )
            }
        }
    )
    assert route == "review_pending"
