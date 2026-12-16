"""Public execution statuses; never exposes prompts or model reasoning."""

from contextvars import ContextVar
from functools import wraps
from uuid import uuid4

turn_guard = ContextVar("turn_guard", default=None)
sequence = ContextVar("progress_sequence", default=None)
parent_step = ContextVar("parent_step", default=None)


def identify(event, skill_id=None):
    if sequence.get() is not None:
        event["step_id"] = uuid4().hex
        if parent_step.get():
            event["parent_step_id"] = parent_step.get()
        if skill_id:
            event["skill_id"] = skill_id
    return event


progress_sink = ContextVar("medical_progress_sink", default=None)
execution_trace = ContextVar("medical_execution_trace", default=None)

NODE_LABELS = {
    "select_skills": "选择并加载技能",
    "decide": "决定下一步行动",
    "execute_action": "执行咨询行动",
    "observe": "检查行动结果",
    "answer_review": "复核回答",
    "input_parse": "解析输入",
    "pre_risk": "检查紧急风险",
    "route": "识别本次咨询意图",
    "plan": "规划所需任务",
    "skills": "检索知识与执行任务",
    "evidence_validation": "核对检索证据",
    "post_risk": "复核健康风险",
    "answer": "生成回答",
    "emergency_answer": "提供紧急安全提示",
    "clarification_answer": "整理需要补充的信息",
    "task_failure_answer": "处理任务异常",
    "no_evidence_answer": "说明证据不足",
    "medicine_unconfirmed_answer": "提示核对药品身份",
    "mental_review_pending_answer": "提示专业复核",
    "permission_denied_answer": "检查附件权限",
    "update_memory": "保存咨询记录",
}


def publish(event):
    if sequence.get() is not None:
        event["seq"] = next(sequence.get())
    trace = execution_trace.get()
    if trace is not None:
        for index, previous in enumerate(trace):
            if previous.get("step_id", previous["step"]) == event.get(
                "step_id", event["step"]
            ):
                trace[index] = event
                break
        else:
            trace.append(event)
    sink = progress_sink.get()
    if sink:
        sink(event)


def track_node(name, function):
    @wraps(function)
    async def run(state):
        updates = {}
        guard = turn_guard.get()
        if guard and name in {
            "route",
            "select_skills",
            "decide",
            "execute_action",
            "post_risk",
            "answer",
            "answer_review",
        }:
            updates = guard(state) or {}
        event = {"type": "progress", "step": name, "label": NODE_LABELS[name]}
        identify(
            event,
            (
                state.get("decision", {}).get("skill_id")
                if name == "execute_action"
                else None
            ),
        )
        token = parent_step.set(event.get("step_id"))
        publish({**event, "status": "running"})
        try:
            result = await function({**state, **updates} if updates else state)
            if updates:
                result = {**updates, **result}
        except Exception:
            publish({**event, "status": "failed"})
            raise
        finally:
            parent_step.reset(token)
        publish({**event, "status": "completed"})
        return result

    return run
