"""Empathetic mental-health support with deterministic crisis routing."""

import os
from abc import ABC, abstractmethod
from typing import Any, Dict, Optional

import httpx

from .base import Skill, SkillContext

SELF_HARM_TERMS = ("自杀", "不想活", "活不下去", "结束生命", "伤害自己", "自残")
OTHER_HARM_TERMS = ("杀了他", "杀人", "伤害别人", "伤害他人", "报复他们")
IMMINENCE_TERMS = ("现在", "马上", "已经准备", "有计划", "刀", "药已经", "楼顶", "遗书")
DISTRESS_TERMS = ("抑郁", "焦虑", "绝望", "崩溃", "恐慌", "睡不着", "很痛苦", "撑不住")


def approved_review(review):
    return (
        isinstance(review, dict)
        and review.get("status") == "approved"
        and isinstance(review.get("reviewed_by"), str)
        and bool(review["reviewed_by"].strip())
    )


class ProfessionalReviewer(ABC):
    @abstractmethod
    async def review(self, assessment: Dict[str, Any]) -> Dict[str, Any]:
        """Return review status and optional reviewer notes."""


class HttpProfessionalReviewer(ProfessionalReviewer):
    def __init__(self, url: Optional[str] = None, token: Optional[str] = None):
        self.url = url or os.getenv("MENTAL_REVIEW_API_URL", "")
        self.token = token or os.getenv("MENTAL_REVIEW_API_TOKEN", "")

    async def review(self, assessment: Dict[str, Any]) -> Dict[str, Any]:
        if not self.url:
            return {
                "status": "pending_professional_review",
                "reviewed_by": None,
                "note": "尚未配置专业审核服务",
            }
        headers = {"Authorization": "Bearer %s" % self.token} if self.token else {}
        async with httpx.AsyncClient(timeout=8.0) as client:
            response = await client.post(self.url, json=assessment, headers=headers)
            response.raise_for_status()
            result = response.json()
        return {
            "review_id": result.get("review_id"),
            "status": result.get("status", "pending_professional_review"),
            "reviewed_by": result.get("reviewed_by"),
            "note": result.get("note", ""),
        }


def assess_mental_crisis(text: str) -> Dict[str, Any]:
    self_harm = [term for term in SELF_HARM_TERMS if term in text]
    other_harm = [term for term in OTHER_HARM_TERMS if term in text]
    imminent = [term for term in IMMINENCE_TERMS if term in text]
    distress = [term for term in DISTRESS_TERMS if term in text]
    if (self_harm or other_harm) and imminent:
        level = "imminent"
    elif self_harm or other_harm:
        level = "high"
    elif distress:
        level = "moderate"
    else:
        level = "low"
    return {
        "risk_level": level,
        "self_harm_signals": self_harm,
        "other_harm_signals": other_harm,
        "imminence_signals": imminent,
        "distress_signals": distress,
        "requires_crisis_routing": level in {"imminent", "high"},
    }


class MentalSupportSkill(Skill):
    name = "mental_support"

    def __init__(self, reviewer: Optional[ProfessionalReviewer] = None):
        self.reviewer = reviewer or HttpProfessionalReviewer()

    async def run(self, context: SkillContext) -> Dict[str, Any]:
        assessment = assess_mental_crisis(context.user_input)
        level = assessment["risk_level"]
        if level in {"imminent", "high"}:
            response = (
                "听起来你正在承受非常强烈的痛苦，谢谢你告诉我。你的安全现在最重要。"
                "请立即远离可能用于伤害自己或他人的物品，联系当地急救或报警电话，"
                "并请一位可信任的人现在陪在你身边。不要独自承担，也不要独自驾车。"
            )
            questions = [
                "你现在是否已经有具体计划、时间或可用工具？",
                "你身边是否有可以马上联系并陪伴你的人？",
            ]
        else:
            response = (
                "听起来这段时间真的很不容易。你愿意说出来已经是重要的一步，"
                "我可以先陪你把现在最难受的部分理清。"
            )
            questions = [
                "这种感受持续多久了，最近是否明显加重？",
                "它对睡眠、饮食、工作学习造成了多大影响？",
                "你最近有没有伤害自己或他人的想法？",
            ]
        review = await self.reviewer.review(
            {"assessment": assessment, "response": response, "questions": questions}
        )
        return {
            "empathetic_response": response,
            "brief_assessment_questions": questions,
            "assessment": assessment,
            "crisis_route": (
                "emergency_services_and_trusted_person"
                if assessment["requires_crisis_routing"]
                else "continue_support"
            ),
            "professional_review": review,
            "review_required": True,
        }
