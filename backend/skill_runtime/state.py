WAITING = {"clarification_required", "medicine_identity_unconfirmed", "skill_input"}
CONFIRM = {
    "official/health-planning",
    "official/health-profile",
    "official/follow-up",
    "official/lifestyle-coaching",
    "official/skill-creator",
}


def skill_outcome(result):
    selected = result.get("selected_skills", result.get("requested_skills", []))
    reason = result.get("branch_reason")
    status = "completed"
    if reason in {"emergency_risk", "mental_health_crisis"}:
        status = "escalated"
    elif reason == "professional_review_pending":
        status = "waiting_review"
    elif reason in WAITING:
        status = "waiting_input"
    elif reason:
        status = "failed"
    elif CONFIRM.intersection(selected):
        status = "waiting_confirmation"
    asked = list(result.get("skill_run", {}).get("asked_fields", []))
    if status == "waiting_input":
        messages = result.get("assistant_messages", [])
        asked.extend(k for k, q in available_questions(result).items() if q in messages)
    owners = {
        record["result"]["task_id"]: record["skill_id"]
        for record in result.get("action_records", [])
        if record.get("skill_id") and record["result"].get("task_id")
    }
    refs = {}
    for evidence in result.get("evidences", []):
        owner = owners.get(evidence.metadata.get("task_id"))
        if owner:
            refs.setdefault(owner, []).append(evidence.evidence_id)
    ticket = None
    if status == "waiting_review":
        records = [
            r
            for r in result.get("action_records", [])
            if r["skill"] == "mental_support"
        ]
        if len(records) == 1:
            review = records[0]["result"].get("output", {}).get("professional_review")
            if isinstance(review, dict):
                ticket = review.get("review_id")
                if (
                    not isinstance(ticket, str)
                    or not ticket.strip()
                    or len(ticket) > 200
                ):
                    ticket = None
    return dict(
        plan_draft=(
            result.get("reviewed_plan") if status == "waiting_confirmation" else None
        ),
        review_id=ticket,
        asked_fields=asked,
        selected_skills=selected,
        skill_status=status,
        selection_source=result.get("selection_source", "manual"),
        steps=[
            dict(
                result_refs=refs.get(s["skill_id"], []),
                **{k: s[k] for k in ("skill_id", "version", "digest", "parents")},
            )
            for s in result.get("skill_plan", [])
        ],
    )


QUESTIONS = {
    "duration": "这种情况持续多久了？",
    "symptom": "目前最困扰你的症状是什么？",
    "change": "与之前相比，这种情况有什么变化？",
    "impact": "这对你的日常活动有什么影响？",
    "goal": "你最想达成的目标是什么？",
    "constraints": "有哪些时间或生活习惯方面的限制？",
    "profile": "希望核对哪个档案字段？",
    "workflow": "希望这个技能在什么场景下帮你做什么？",
    "visit": "这次就诊最想解决什么问题？",
    "focus": "这次你最想解决的问题是什么？",
}
FIELDS = {
    "symptom-interview": ("symptom", "duration", "change", "impact"),
    "symptom-triage": ("symptom", "duration", "change", "impact"),
    "health-planning": ("goal", "constraints"),
    "follow-up": ("change", "goal", "constraints"),
    "lifestyle-coaching": ("constraints", "goal"),
    "health-profile": ("profile",),
    "skill-creator": ("workflow",),
    "visit-preparation": ("visit", "symptom", "duration"),
}


def available_questions(state):
    asked = state.get("skill_run", {}).get("asked_fields", [])
    fields = [
        field
        for key in state.get("selected_skills", [])
        for field in FIELDS.get(key.removeprefix("official/"), ("focus",))
    ]
    return {k: QUESTIONS[k] for k in fields or ["focus"] if k not in asked}
