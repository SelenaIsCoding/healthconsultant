"""Deterministic safety rules shared by action decisions and result routing."""

from backend.skills import (
    TaskDAGScheduler,
    SkillExecutor,
    SkillRegistry,
    RAGRetrievalSkill,
    ReportReaderSkill,
    MedicineReaderSkill,
    MentalSupportSkill,
    WebSearchSkill,
)
from backend.schemas import TaskStatus

SAFETY_SKILLS = frozenset({"report_reader", "medicine_reader", "mental_support"})
REQUIRED_SKILLS = {
    "read_report": "report_reader",
    "read_medicine": "medicine_reader",
    "mental_support": "mental_support",
}


def execution_query(skill_name, requested_query, user_input):
    if skill_name in SAFETY_SKILLS:
        return user_input
    return requested_query.strip() or user_input


def safety_result_branch(results):
    """Emergency beats failure, which beats unmet confirmation/review conditions."""
    branches = set()
    for result in results:
        if hasattr(result, "model_dump"):
            result = result.model_dump(mode="json")
        name = result.get("skill_name")
        if name not in SAFETY_SKILLS:
            continue
        if result.get("status") != TaskStatus.SUCCEEDED:
            branches.add("task_failure")
            continue
        output = result.get("output")
        if not isinstance(output, dict):
            branches.add("task_failure")
            continue
        if name == "medicine_reader":
            if output.get("severe_adverse_reaction"):
                branches.add("emergency")
            if output.get("identity_status") != "confirmed":
                branches.add("medicine_unconfirmed")
        if name == "mental_support":
            if (output.get("assessment") or {}).get("requires_crisis_routing"):
                branches.add("emergency")
            from backend.skills.mental_support import approved_review

            if not approved_review(output.get("professional_review")):
                branches.add("review_pending")
    return next(
        (
            branch
            for branch in (
                "emergency",
                "task_failure",
                "medicine_unconfirmed",
                "review_pending",
            )
            if branch in branches
        ),
        "continue",
    )


def completion_gate(records, tasks):
    """Return a blocking branch and an optional required task, never a model guess."""
    results = []
    for record in records:
        result = dict(record.get("result") or {})
        result["skill_name"] = record.get("skill")
        results.append(result)
    branch = safety_result_branch(results)
    if branch != "continue":
        return branch, None
    succeeded = {
        result["skill_name"]
        for result in results
        if result.get("status") == TaskStatus.SUCCEEDED
    }
    for task in tasks:
        skill = REQUIRED_SKILLS.get(task.task_id)
        if skill and skill not in succeeded:
            return "call_skill", task
    return "continue", None


def available_skills(state):
    skills = {
        "rag_retrieval": "检索本地健康知识，优先使用",
        "medicine_reader": "使用OCR及Chinese-CLIP识别药盒图片候选，核验药品身份和安全信息",
        "mental_support": "心理支持和危机评估，需要专业审核",
    }
    if state.get("attachments"):
        skills["report_reader"] = "读取当前用户已授权的报告附件"
    records = state.get("action_records", [])
    local_attempt = any(r["skill"] == "rag_retrieval" for r in records)
    web_used = any(r["skill"] == "web_search" for r in records)
    if (
        state.get("search_enabled")
        and local_attempt
        and not web_used
        and not state.get("evidences")
    ):
        skills["web_search"] = "本地证据不足时检索可信医疗网页"
    return skills


async def run_skills(state, tasks, query):
    skills = [
        RAGRetrievalSkill(state["rag_pipeline"]),
        ReportReaderSkill(),
        MedicineReaderSkill(),
        MentalSupportSkill(),
        WebSearchSkill(),
    ]
    return await TaskDAGScheduler(
        SkillExecutor(SkillRegistry(skills)), max_concurrency=2
    ).run(
        tasks,
        query,
        metadata={
            "stop_on_emergency": True,
            "package_labels": state.get("package_labels", {}),
            "attachments": state.get("attachments", []),
            "scene_label": state.get("scene_label", ""),
            "scene_attribute": state.get("scene_attribute", {}),
        },
    )
