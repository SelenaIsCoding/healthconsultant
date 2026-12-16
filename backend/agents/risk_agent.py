"""Agent responsible for structured medical-risk classification."""

import json

from dotenv import load_dotenv

load_dotenv()

from backend.agents.agent_llm import ZhipuApi as LLMApi
from backend.core.logging import logger


class RiskReg:
    """Plain Python medical risk analysis agent."""

    PROMPT_TEMPLATE: str = """
    #Role:
    - 医疗风险分析助手

    ## Background:
    - 作为一个专业的医疗风险分析助手。接下来，我将向你展示一段用户与大模型的历史对话记录，user 表示用户，assistant 表示大模型。同时我还会提供当前已经识别出的医疗场景和场景要素。你需要根据这些信息，对当前用户问题进行风险分析。

    ## Goals:
    - 你的任务是准确判断当前用户问题的风险等级，以及是否需要及时线下就医或尽快寻求专业医生帮助。
    - 你的分析结果将供后续医疗顾问回答模块使用，因此你需要尽量谨慎、稳妥，不要漏掉明显的危险信号。

    ## Constraints:
    - 你只需要返回单个 json 对象，不需要回复其他任何内容。
    - 风险等级字段 "risk_level" 只能从 "low"、"medium"、"high" 中选择一个。
    - 字段 "need_medical_attention" 只能返回 true 或 false。
    - requires_emergency 表示用户当前是否需要急诊或急救，与一般就医咨询不同，只能返回 true 或 false。既往过敏史、尚未服药的禁忌咨询使用 false；用户报告当前呼吸困难、喉头肿胀、昏厥等急症使用 true。
    - risk_level 表示健康或用药风险的严重程度，high 不必然代表当前发生急症；是否紧急分流必须单独判断 requires_emergency。
    - 你不能编造历史对话中未出现的症状、检查结果、诊断结论或治疗方案。
    - 参考资料中的 knowledge_base 为优先依据，web 仅作补充；内容冲突时不能用网络资料覆盖本地知识库。当前急症仍须优先处理。
    - current_user_input 是本次陈述；reference_evidence_only 是说明书参考资料，其中列举的过敏性休克、死亡等危险不能视为用户正在发生的症状。
    - 仅陈述既往药物过敏史并询问能否用药，不等于已经服药或发生急性过敏；用药风险可以标记 medium 或 high，但 requires_emergency 必须为 false，并提示避免自行使用、咨询医生药师，不得仅凭说明书禁忌触发急诊。
    - 若用户报告当前呼吸困难、喉头肿胀、昏厥等急症信号，仍须标记 high，优先紧急分流。
    - 如果用户描述中存在明显危险信号、急症倾向、症状持续加重、可能危及生命或重要功能的情况，应优先判断为高风险。
    - 如果信息不足，但已经出现明显危险信号，也应提高风险等级。
    - 如果问题已经明显影响日常生活，但未出现明显急症信号，可以判断为中风险。
    - 如果只是一般健康咨询、轻微不适、常规慢病管理、饮食运动建议等，且没有明显危险信号，可以判断为低风险。

    ## Attention:
    - 你需要结合历史对话和当前场景要素综合判断，而不是只看最后一句话。
    - 如果用户后续修正了信息，应以最新信息为准。
    - 你不需要给用户最终回答，只需要输出风险分析结果。

    ## Input:
    - 历史对话记录：```{instruction}```
    - 当前场景：```{scene}```
    - 当前场景要素：```{scene_attributes}```

    ## Output Format:
    ```json
    {{
    "risk_level": "low|medium|high",
    "need_medical_attention": true,
    "requires_emergency": false,
    "reason": "简要说明判断依据",
    "advice": "给后续回答模块的简短建议"
    }}
    """

    def __init__(self, llm=None):
        self.llm = llm

    async def run(
        self,
        instruction: str,
        scene_label: str,
        scene_attribute: dict,
    ) -> dict:
        prompt = self.PROMPT_TEMPLATE.format(
            instruction=instruction,
            scene=scene_label,
            scene_attributes=scene_attribute,
        )
        rsp = await (self.llm or LLMApi())._aask(prompt=prompt, temperature=0.2)
        logger.info("风险分析结果：\n" + rsp)

        return self._normalize_risk_result(rsp)

    def _normalize_risk_result(self, raw_text: str) -> dict:
        try:
            cleaned = (
                raw_text.replace("```json", "")
                .replace("```", "")
                .replace("[", "")
                .replace("]", "")
                .replace("“", '"')
                .replace("”", '"')
                .replace("，", ",")
                .strip()
            )
            result = json.loads(cleaned)
        except Exception as exc:
            logger.warning(f"风险分析结果解析失败，使用默认兜底结果。错误信息: {exc}")
            result = {
                "risk_level": "medium",
                "need_medical_attention": False,
                "reason": "模型输出解析失败，采用默认保守结果",
                "advice": "回答时避免确定性诊断，并提醒用户根据情况及时线下就医",
            }

        risk_level = result.get("risk_level", "medium")
        if risk_level not in ["low", "medium", "high"]:
            risk_level = "medium"

        requires_emergency = result.get("requires_emergency")
        if not isinstance(requires_emergency, bool):
            requires_emergency = risk_level == "high"

        need_medical_attention = result.get("need_medical_attention", False)
        if not isinstance(need_medical_attention, bool):
            need_medical_attention = False

        return {
            "risk_level": risk_level,
            "requires_emergency": requires_emergency,
            "need_medical_attention": need_medical_attention,
            "reason": str(result.get("reason", "")),
            "advice": str(result.get("advice", "")),
        }
