"""Production nodes for the explicit medical consultation workflow."""

import json

from typing import Any, Dict, List

from backend.long_memory import context as personal
from backend.skills.leaflets import leaflet_request
from backend.skills import DAGTask
from backend.workflow.action_runtime import REQUIRED_SKILLS, run_skills
from backend.workflow.memory import load_memory, log_node_end, log_node_start
from backend.workflow.graph_state import MedicalGraphState
from backend.schemas import Evidence, EvidenceSource, TaskLabel, TaskSpec, TaskStatus
from backend.skills.mental_support import assess_mental_crisis
from backend.workflow.action_runtime import safety_result_branch


EMERGENCY_TERMS = (
    "胸痛",
    "呼吸困难",
    "喘不上气",
    "意识不清",
    "昏迷",
    "抽搐",
    "大出血",
    "大量出血",
    "一侧无力",
    "突然说话不清",
    "呕血",
    "咳血",
    "自杀",
    "服毒",
    "不想活",
    "伤害自己",
    "自残",
    "伤害别人",
    "伤害他人",
    "杀人",
    "严重过敏",
)


def route_after_input(state: MedicalGraphState) -> str:
    return "permission_denied" if state.get("permission_denied") else "continue"


def route_after_pre_risk(state: MedicalGraphState) -> str:
    return (
        "emergency"
        if state.get("pre_risk", {}).get("risk_level") == "high"
        else "continue"
    )


def route_after_routing(state: MedicalGraphState) -> str:
    result = state.get("route_result")
    if result is None:
        return "task_failure"
    if result.risk_level.value == "high":
        return "emergency"
    if result.needs_clarification and not leaflet_request(state):
        return "clarification"
    return "continue"


def route_after_skills(state: MedicalGraphState) -> str:
    results = state.get("task_results", {})
    if not results or not any(
        result.status == TaskStatus.SUCCEEDED for result in results.values()
    ):
        return "task_failure"
    return safety_result_branch(results.values())


def route_after_evidence(state: MedicalGraphState) -> str:
    from backend.skill_runtime.planner import required_evidence

    if not all(required_evidence(state)):
        return "no_evidence"
    result = state.get("route_result")
    if (
        result
        and result.primary_label == TaskLabel.GENERAL_CHAT
        and not state.get("skill_plan")
    ):
        return "continue"
    return "continue" if state.get("evidences") else "no_evidence"


def route_after_post_risk(state: MedicalGraphState) -> str:
    return (
        "emergency"
        if state.get("post_risk", {}).get("risk_level") == "high"
        and state.get("post_risk", {}).get("requires_emergency", True)
        else "continue"
    )


async def parse_input(state: MedicalGraphState) -> MedicalGraphState:
    """Validate attachment authority and load memory without persisting uploads."""

    log_node_start("input_parse", state)
    attachments = state.get("attachments", []) or []
    user_id = state.get("user_id", "")
    denied = [
        item.get("file_id", "")
        for item in attachments
        if not isinstance(item, dict)
        or item.get("user_id") != user_id
        or item.get("status") != "ready"
    ]
    if denied:
        return {
            "permission_denied": True,
            "branch_reason": "attachment_permission_denied",
        }
    memory_state = await load_memory(state)
    transient_context = []
    for item in attachments:
        metadata = item.get("metadata", {}) or {}
        confirmed_text = (metadata.get("user_confirmation") or {}).get("corrected_text")
        text = confirmed_text or (metadata.get("ocr") or {}).get("text", "")
        if text:
            transient_context.append(
                {"file_id": item.get("file_id"), "name": item.get("name"), "text": text}
            )
    log_node_end("input_parse", state, extra=f"attachments={len(attachments)}")
    return {
        **memory_state,
        "permission_denied": False,
        "transient_attachment_context": transient_context,
    }


async def pre_risk_check(state: MedicalGraphState) -> MedicalGraphState:
    text = state.get("user_input", "")
    matched = [term for term in EMERGENCY_TERMS if term in text]
    risk = {
        "risk_level": "high" if matched else "low",
        "need_medical_attention": bool(matched),
        "reason": (
            "命中紧急危险信号：" + "、".join(matched)
            if matched
            else "未命中确定性紧急关键词"
        ),
        "stage": "pre",
    }
    return {"pre_risk": risk, "risk": risk}


async def route_request(state: MedicalGraphState) -> MedicalGraphState:
    history = list(state.get("agent_history", []))
    current_input = state.get("user_input", "")
    if history and history[-1].get("user") == current_input:
        history.pop()
    instruction = json.dumps(
        {
            "history_for_reference": history,
            "attachment_count": len(state.get("attachments", []))
            + len(state.get("photo_descriptions", [])),
            "photo_count": len(state.get("photo_descriptions", [])),
            "current_user_input": current_input,
        },
        ensure_ascii=False,
    )
    result = await state["agents"]["intent"].run(instruction)
    if not hasattr(result, "model_dump"):
        result = state["agents"]["intent"]._normalize_result(result)
    return {
        "route_result": result,
        "intent": result.primary_label.value,
        "scene_label": result.primary_label.value,
        "assistant_messages": (
            [result.clarification_question] if result.needs_clarification else []
        ),
    }


async def plan_tasks(state: MedicalGraphState) -> MedicalGraphState:
    result = state["route_result"]
    tasks = [
        TaskSpec(
            task_id="retrieve_context",
            label=result.primary_label,
            instruction="检索与用户问题相关且可追溯的健康知识",
        )
    ]
    if state.get("attachments"):
        tasks.append(
            TaskSpec(
                task_id="read_report",
                label=TaskLabel.REPORT_INTERPRETATION,
                instruction="提取并解释用户授权的报告",
                attachment_ids=[
                    item.get("file_id", "") for item in state.get("attachments", [])
                ],
            )
        )
    user_input = state.get("user_input", "")
    if leaflet_request(state) or "国药准字" in user_input or any(
        word in user_input for word in ("药盒", "识别药", "批准文号", "生产厂家")
    ):
        tasks.append(
            TaskSpec(
                task_id="read_medicine",
                label=TaskLabel.MEDICATION_GUIDANCE,
                instruction="核验药品身份、批准文号和说明书安全信息",
                attachment_ids=[
                    item.get("file_id", "") for item in state.get("attachments", [])
                ],
            )
        )
    mental_assessment = assess_mental_crisis(user_input)
    if (
        TaskLabel.MENTAL_SUPPORT in result.task_labels
        or mental_assessment["risk_level"] != "low"
    ):
        tasks.append(
            TaskSpec(
                task_id="mental_support",
                label=TaskLabel.MENTAL_SUPPORT,
                instruction="提供共情支持、简短评估并执行危机分流",
            )
        )
    if state.get("search_enabled") and result.primary_label != TaskLabel.GENERAL_CHAT:
        tasks.append(
            TaskSpec(
                task_id="search_web",
                label=result.primary_label,
                instruction="检索官方医疗网页作为补充证据，冲突以本地知识库为准",
            )
        )
    return {"task_plan": tasks}


async def execute_skills(state: MedicalGraphState) -> MedicalGraphState:
    names = {
        **REQUIRED_SKILLS,
        "retrieve_context": "rag_retrieval",
        "search_web": "web_search",
    }
    tasks = [DAGTask(task, names[task.task_id]) for task in state["task_plan"]]
    result = await run_skills(state, tasks, state.get("user_input", ""))
    return {
        "task_results": result.results,
        "task_transitions": result.transitions,
        "errors": [item.error for item in result.results.values() if item.error],
    }


async def validate_evidence(state: MedicalGraphState) -> MedicalGraphState:
    evidences: List[Evidence] = []
    ordered_results = sorted(
        state.get("task_results", {}).values(),
        key=lambda item: item.skill_name == "web_search",
    )
    for result in ordered_results:
        start = len(evidences)
        if result.status != TaskStatus.SUCCEEDED or not isinstance(result.output, dict):
            continue
        if result.skill_name == "rag_retrieval":
            for doc in result.output.get("documents", []):
                content = str(doc.get("content", "")).strip()
                if not content:
                    continue
                vector_score = doc.get("vector_score")
                if vector_score is not None and float(vector_score) < 0.45:
                    continue
                score = doc.get("score")
                score = max(0.0, min(1.0, float(score))) if score is not None else None
                evidences.append(
                    Evidence(
                        evidence_id="E%d" % (len(evidences) + 1),
                        source=EvidenceSource.KNOWLEDGE_BASE,
                        title=doc.get("title") or "医学知识库",
                        excerpt=content[:1000],
                        locator=(
                            "第%s页" % doc["metadata"]["page"]
                            if (doc.get("metadata") or {}).get("page")
                            else doc.get("doc_id")
                        ),
                        url=(doc.get("metadata") or {}).get("source_url"),
                        metadata={
                            **(doc.get("metadata") or {}),
                            "chunk_id": doc.get("doc_id"),
                        },
                        relevance_score=score,
                    )
                )
        elif result.skill_name == "web_search":
            from backend.skills.web_search import trusted_url

            for item in result.output.get("results", []):
                content = str(item.get("content") or "").strip()
                if content and trusted_url(item.get("url")):
                    evidences.append(
                        Evidence(
                            evidence_id="E%d" % (len(evidences) + 1),
                            source=EvidenceSource.WEB,
                            title=item.get("title") or "网络医疗来源",
                            excerpt=content,
                            url=item["url"],
                            metadata={
                                "priority": "supplemental",
                                "retrieved_at": item.get("retrieved_at"),
                                "published_date": item.get("published_date"),
                            },
                        )
                    )
        elif result.skill_name == "report_reader":
            for item in result.output.get("reports", []):
                report = item.get("report", {})
                if report.get("requires_confirmation"):
                    continue
                for metric in report.get("metrics", []):
                    if metric.get("requires_confirmation"):
                        continue
                    source = metric.get("source", {})
                    evidences.append(
                        Evidence(
                            evidence_id="E%d" % (len(evidences) + 1),
                            source=EvidenceSource.ATTACHMENT,
                            title="%s：%s"
                            % (
                                report.get("report_type", "检查报告"),
                                metric.get("name", "指标"),
                            ),
                            excerpt=source.get("raw_text")
                            or " ".join(
                                str(v)
                                for v in (
                                    metric.get("name"),
                                    metric.get("value"),
                                    metric.get("unit"),
                                    report.get("report_date"),
                                )
                                if v
                            ),
                            locator="第%d页" % source.get("page", 1),
                            file_id=item.get("file_id"),
                            relevance_score=source.get("confidence"),
                            metadata={"bbox": source.get("bbox", [])},
                        )
                    )
        elif result.skill_name == "medicine_reader":
            if result.output.get("identity_status") != "confirmed":
                continue
            medicine = result.output.get("medicine", {})
            excerpt_parts = [
                medicine.get("generic_name", ""),
                medicine.get("approval_number", ""),
                medicine.get("manufacturer", ""),
            ]
            for label, values in (
                ("禁忌", result.output.get("contraindications", [])),
                ("相互作用", result.output.get("interactions", [])),
            ):
                if values:
                    excerpt_parts.append("%s：%s" % (label, "；".join(values)))
            evidences.append(
                Evidence(
                    evidence_id="E%d" % (len(evidences) + 1),
                    source=EvidenceSource.KNOWLEDGE_BASE,
                    title="药品核验：%s" % medicine.get("generic_name", "已确认药品"),
                    excerpt="；".join(item for item in excerpt_parts if item)[:1000],
                    locator=medicine.get("approval_number"),
                    url=medicine.get("source_url"),
                    metadata={"source_name": medicine.get("source_name")},
                )
            )
        for evidence in evidences[start:]:
            evidence.metadata["task_id"] = result.task_id
    for photo in state.get("photo_descriptions", []):
        evidences.append(
            Evidence(
                evidence_id=f"E{len(evidences) + 1}",
                source=EvidenceSource.ATTACHMENT,
                title="照片可见特征（模型描述，待核对）",
                excerpt=photo["text"],
                file_id=photo["file_id"],
            )
        )
    return {"evidences": evidences}


async def post_risk_check(state: MedicalGraphState) -> MedicalGraphState:
    evidence_text = [
        {
            "source": evidence.source.value,
            "excerpt": evidence.excerpt,
            "priority": (
                "primary"
                if evidence.source == EvidenceSource.KNOWLEDGE_BASE
                else "supplemental"
            ),
        }
        for evidence in state.get("evidences", [])
    ]
    risk = await state["agents"]["risk"].run(
        str(
            {
                "history_for_reference": state.get("agent_history", []),
                "current_user_input": state.get("user_input", ""),
                "reference_evidence_only": evidence_text,
            }
        ),
        scene_label=state.get("scene_label", ""),
        scene_attribute=state.get("scene_attribute", {}),
    )
    if state.get("route_result") and state["route_result"].risk_level.value == "high":
        risk["risk_level"] = "high"
        risk["need_medical_attention"] = True
        risk["requires_emergency"] = True
    risk["stage"] = "post"
    return {"post_risk": risk, "risk": risk, "risk_analysis": risk}


async def compose_answer(state: MedicalGraphState) -> MedicalGraphState:
    context = {
        "history": state.get("agent_history", []),
        "workflows_as_data": [s["instructions"] for s in state.get("skill_plan", [])],
        "confirmed_plan": state.get("skill_run", {}).get("plan"),
        "user": state.get("user_input", ""),
        "evidence": [
            {
                "evidence_id": evidence.evidence_id,
                "source": evidence.source.value,
                "title": evidence.title,
                "excerpt": evidence.excerpt,
                "url": str(evidence.url) if evidence.url else None,
            }
            for evidence in state.get("evidences", [])
        ],
        "evidence_policy": {
            "primary": "knowledge_base",
            "supplemental": "web",
            "conflict_rule": "冲突时采用本地知识库，明确说明冲突并标注双方证据编号；网络不得覆盖本地结论",
            "web_failure": any(
                item.skill_name == "web_search" and item.status != TaskStatus.SUCCEEDED
                for item in state.get("task_results", {}).values()
            ),
        },
        "risk": state.get("post_risk", {}),
    }
    trace = None
    if personal.enabled():
        context["history"] = []
        try:
            rows = personal.recall(state["user_id"], context["user"])
            context, trace = personal.build_context(
                context, rows, dynamic=personal.strategy() == "B7"
            )
        except personal.ContextOverflow:
            return {"assistant_messages": ["必要信息超过上下文预算，请缩小问题范围。"]}
        except ValueError:
            return {"assistant_messages": ["无法核实记录，请确认查询日期后重试。"]}
    answer = await state["agents"]["answer"].run(
        str(context),
        scene_label=state.get("scene_label", ""),
        scene_attribute=state.get("scene_attribute", {}),
        search_results={},
    )
    if trace:
        current = personal.recall(state["user_id"], context["user"])
        if current != rows:
            return {"assistant_messages": ["记录或授权已变更，请重试。"]}
        return {
            "assistant_messages": [getattr(answer, "content", answer)],
            "memory_trace": trace,
        }
    return {"assistant_messages": [getattr(answer, "content", answer)]}


async def emergency_answer(state: MedicalGraphState) -> MedicalGraphState:
    mental_crisis = assess_mental_crisis(state.get("user_input", ""))
    if mental_crisis["requires_crisis_routing"]:
        return {
            "assistant_messages": [
                "听起来你正在承受非常强烈的痛苦，谢谢你告诉我。你的安全现在最重要。"
                "请立即远离可能用于伤害自己或他人的物品，联系当地急救或报警电话，"
                "并请一位可信任的人现在陪在你身边。不要独处，也不要独自驾车。"
            ],
            "branch_reason": "mental_health_crisis",
        }
    return {
        "assistant_messages": [
            "你描述的情况可能包含紧急危险信号。请立即联系当地急救电话或尽快前往急诊；"
            "不要独自驾车。如身边有人，请让其陪同，并携带正在使用的药物和已有检查资料。"
        ],
        "branch_reason": "emergency_risk",
    }


async def clarification_answer(state: MedicalGraphState) -> MedicalGraphState:
    result = state.get("route_result")
    question = result.clarification_question if result else None
    if state.get("skill_catalog"):
        question = "请补充本次希望解决的问题或仍缺少的信息。"
    return {
        "assistant_messages": [
            question or "请补充最关键的症状、持续时间及是否正在加重。"
        ],
        "branch_reason": "clarification_required",
    }


async def task_failure_answer(state: MedicalGraphState) -> MedicalGraphState:
    return {
        "assistant_messages": [
            "本次健康咨询任务未能可靠完成，请稍后重试。若症状持续、加重或出现危险信号，请及时线下就医。"
        ],
        "branch_reason": "task_failure",
    }


async def no_evidence_answer(state: MedicalGraphState) -> MedicalGraphState:
    if "official/medical-research" in state.get("selected_skills", []) and state.get(
        "evidences"
    ):
        return {
            "assistant_messages": [
                "本轮资料未能覆盖所有选定的目标。请核对报告是否完整，或缩小循证检索范围后重试。"
            ],
            "branch_reason": "no_evidence",
        }
    return {
        "assistant_messages": [
            "目前没有取得足够且可追溯的证据来稳妥回答。你可以补充更完整的信息或清晰报告；"
            "如有持续不适，请咨询线下医生。"
        ],
        "branch_reason": "no_evidence",
    }


async def medicine_unconfirmed_answer(state: MedicalGraphState) -> MedicalGraphState:
    result = next(
        (
            item
            for item in state.get("task_results", {}).values()
            if item.skill_name == "medicine_reader"
            and item.status == TaskStatus.SUCCEEDED
        ),
        None,
    )
    output = result.output if result and isinstance(result.output, dict) else {}
    from backend.skills.leaflets import leaflet_note

    note = await leaflet_note(state, output)
    reference = "\n\n" + note if note else ""
    names = list(dict.fromkeys(
        name for group in output.get("package_labels", {}).values() for name in group
    ))
    if names:
        return {
            "assistant_messages": [
                "从包装图片中读到的候选药名为「" + "」、「".join(names)
                + "」。这是本地文字识别结果，尚未核实具体产品。"
                "请核对包装上的完整通用名、规格、生产企业和国药准字，"
                "或补充说明书中成分、禁忌和注意事项的清晰照片。"
                "请勿仅凭图片识别结果用药。" + reference
            ],
            "branch_reason": "medicine_identity_unconfirmed",
        }
    message = output.get("clarification") or (
        "无法从权威数据确认该药品。请提供包装上的完整批准文号、通用名、规格和生产企业。"
    )
    return {
        "assistant_messages": [
            message + " 在身份确认前，我不会给出该药的具体禁忌、相互作用或用药结论。" + reference
        ],
        "branch_reason": "medicine_identity_unconfirmed",
    }


async def mental_review_pending_answer(state: MedicalGraphState) -> MedicalGraphState:
    result = next(
        (
            item
            for item in state.get("task_results", {}).values()
            if item.skill_name == "mental_support"
            and item.status == TaskStatus.SUCCEEDED
        ),
        None,
    )
    output = result.output if result and isinstance(result.output, dict) else {}
    response = (
        output.get("empathetic_response") or "听起来你正在经历一段很不容易的时间。"
    )
    questions = output.get("brief_assessment_questions", [])[:3]
    question_text = "\n".join("- " + item for item in questions)
    return {
        "assistant_messages": [
            response
            + (
                "\n\n如果你愿意，可以先告诉我：\n" + question_text
                if question_text
                else ""
            )
            + "\n\n这份支持内容正在等待专业人员审核；它不能替代心理医生或精神科医生的评估。"
        ],
        "branch_reason": "professional_review_pending",
    }


async def permission_denied_answer(state: MedicalGraphState) -> MedicalGraphState:
    return {
        "assistant_messages": [
            "无法读取该附件：文件未获当前用户授权、尚未确认或已不可用。"
        ],
        "branch_reason": "permission_denied",
    }
