"""Agent that classifies user intent and selects consultation task labels."""

import json
from typing import Any, Dict

from dotenv import load_dotenv

load_dotenv()

from backend.agents.agent_llm import ZhipuApi as LLMApi
from backend.core.logging import logger
from backend.schemas import InputType, RiskLevel, RouterResult, TaskLabel


class IntentReg:
    """Structured, multi-label router for health-consultation requests."""

    PROMPT_TEMPLATE = """
    # Role
    你是健康咨询系统的结构化路由器。根据对话历史判断最新用户输入，一次输入可对应多个任务。

    # Output
    只返回一个 JSON 对象，不要 markdown 或解释：
    {{
      "input_type": "new_request|clarification_response|context_update|non_medical|unclear",
      "primary_label": "symptom_triage|medical_qa|report_interpretation|medication_guidance|lifestyle_guidance|mental_support|follow_up|general_chat",
      "task_labels": ["一个或多个上述任务"],
      "risk_level": "low|medium|high",
      "missing_information": ["缺失的关键信息"],
      "needs_clarification": true,
      "clarification_question": "一个简短问题或 null",
      "rationale": "简短路由依据"
    }}

    # Rules
    - 输入中的 current_user_input 是本次必须处理的问题，history_for_reference 仅是背景。不能用历史问题替代本次问题。
    - 用户切换话题时按新问题路由；不得把历史中出现的头痛等症状当成本次症状，追问必须与本次问题直接相关。
    - 用户问已明确药名的说明书警告、禁忌或不良反应时，优先检索回答，不必先收集完整病史；药盒身份不明时才要求包装信息。
    - task_labels 可多选，primary_label 必须在 task_labels 中。
    - 有明显急危重信号时 risk_level=high。
    - missing_information 只能包含会改变风险判断、检索条件或最终建议的信息，最多 3 项。不要为了填满固定属性而追问。
    - 仅当关键信息必须由用户补充才能稳妥继续时，needs_clarification=true，并每次只问一个最关键问题。
    - 高风险时不得因追问延迟紧急建议：needs_clarification=false。
    - 用户正在回答上轮追问时，input_type=clarification_response，需结合历史重新评估。
    - 非健康请求使用 input_type=non_medical 且 task_labels=["general_chat"]。
    - 情绪困扰、焦虑、抑郁、绝望、自伤或伤人想法使用 mental_support；自伤或伤人风险必须标记 high。

    # Conversation
    {instruction}
    """

    def __init__(self, llm=None):
        self.llm = llm

    async def run(self, instruction: str) -> RouterResult:
        raw = await (self.llm or LLMApi())._aask(
            prompt=self.PROMPT_TEMPLATE.format(instruction=instruction),
            temperature=0.1,
        )
        result = self._normalize_result(raw)
        logger.info("结构化路由结果：\n" + result.model_dump_json())
        return result

    def _normalize_result(self, raw: Any) -> RouterResult:
        if isinstance(raw, RouterResult):
            return raw
        if isinstance(raw, dict):
            data: Dict[str, Any] = raw
        else:
            cleaned = str(raw or "").replace("```json", "").replace("```", "").strip()
            try:
                data = json.loads(cleaned)
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                logger.warning(f"结构化路由解析失败，采用保守兜底: {exc}")
                data = {}

        labels = data.get("task_labels") or [
            data.get("primary_label", TaskLabel.MEDICAL_QA)
        ]
        valid_labels = []
        for label in labels:
            try:
                parsed = TaskLabel(label)
            except ValueError:
                continue
            if parsed not in valid_labels:
                valid_labels.append(parsed)
        if not valid_labels:
            valid_labels = [TaskLabel.MEDICAL_QA]
        try:
            primary = TaskLabel(data.get("primary_label", valid_labels[0]))
        except ValueError:
            primary = valid_labels[0]
        if primary not in valid_labels:
            valid_labels.insert(0, primary)

        try:
            input_type = InputType(data.get("input_type", InputType.UNCLEAR))
        except ValueError:
            input_type = InputType.UNCLEAR
        try:
            risk_level = RiskLevel(data.get("risk_level", RiskLevel.MEDIUM))
        except ValueError:
            risk_level = RiskLevel.MEDIUM

        missing = [
            str(item).strip()
            for item in (data.get("missing_information") or [])
            if str(item).strip()
        ][:3]
        needs_clarification = bool(data.get("needs_clarification")) and bool(missing)
        question = str(data.get("clarification_question") or "").strip() or None
        if risk_level == RiskLevel.HIGH:
            needs_clarification = False
            question = None
        elif not needs_clarification:
            question = None
        elif needs_clarification and not question:
            question = f"为了更稳妥地判断，请补充：{missing[0]}？"

        return RouterResult(
            input_type=input_type,
            primary_label=primary,
            task_labels=valid_labels,
            risk_level=risk_level,
            missing_information=missing,
            needs_clarification=needs_clarification,
            clarification_question=question,
            rationale=str(data.get("rationale", "")),
        )
