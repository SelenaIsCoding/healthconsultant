from .context import instructions
from .permissions import allowed, authorized_tools


def plan(entries, roots, count, edges=()):
    steps = {}

    def add(key, ancestors):
        if (
            key in ancestors
            or len(ancestors) >= 3
            or key not in entries
            or not allowed(entries[key])
        ):
            raise ValueError("流程依赖无效")
        item = entries[key]
        if item["origin"] == "user" and not set(item["tools"]) <= authorized_tools(
            entries
        ):
            raise ValueError("工具权限已撤回")
        if key not in steps:
            if len(steps) >= 6:
                raise ValueError("流程数量超限")
            steps[key] = {
                k: item[k]
                for k in ("skill_id", "version", "digest", "tools", "children")
            }
            steps[key].update(parents=[], instructions=instructions(item, count))
        if ancestors and ancestors[-1] not in steps[key]["parents"]:
            steps[key]["parents"].append(ancestors[-1])
        for child in item["children"]:
            if item["origin"] == "user" or (key, child) in edges:
                add(child, ancestors + [key])

    for root in roots:
        add(root, [])
    for parent, child in edges:
        if child not in steps or parent not in steps[child]["parents"]:
            raise ValueError("未授权的子技能")
    return list(steps.values())


def complete_report(record, attachments):
    reports = record["result"].get("output", {}).get("reports")
    if not isinstance(reports, list) or not reports or len(reports) != len(attachments):
        return False
    for result, source in zip(reports, attachments):
        if not isinstance(result, dict) or result.get("file_id") != source["file_id"]:
            return False
        report = result.get("report")
        if not isinstance(report, dict) or report != source.get("metadata", {}).get(
            "report"
        ):
            return False
        if report.get("requires_confirmation") or not report.get("metrics"):
            return False
        if any(
            not isinstance(m, dict)
            or m.get("requires_confirmation")
            or not m.get("name")
            or m.get("value") is None
            for m in report["metrics"]
        ):
            return False
    return True


def next_required(state, tasks):
    from backend.workflow.action_runtime import (
        REQUIRED_SKILLS,
        SAFETY_SKILLS,
        safety_result_branch,
    )

    records = state.get("action_records", [])
    branch = safety_result_branch([r["result"] for r in records])
    if branch != "continue":
        return dict(next_action="stop" if branch == "task_failure" else branch)
    steps = state.get("skill_plan", [])
    needed = [REQUIRED_SKILLS[t.task_id] for t in tasks if t.task_id in REQUIRED_SKILLS]
    question = state.get("skill_question")
    for step in steps:
        for name in step["tools"]:
            if name in SAFETY_SKILLS or (
                name == "rag_retrieval"
                and (
                    step["skill_id"] == "official/medical-research"
                    or step["skill_id"].startswith("user/")
                )
            ):
                if name == "report_reader" and not state.get("attachments"):
                    question = "请先添加已确认并允许本轮使用的报告。"
                else:
                    needed.append(name)
    completed = {
        r["skill"]
        for r in records
        if r["result"].get("status") == "succeeded"
        and r["result"].get("skill_name") == r["skill"]
        and (
            r["skill"] != "report_reader"
            or complete_report(r, state.get("attachments", []))
        )
        and (
            r["skill"] not in SAFETY_SKILLS
            or (
                r["query"] == state["user_input"]
                and r.get("files")
                == [f["file_id"] for f in state.get("attachments", [])]
            )
        )
    }
    pending = list(dict.fromkeys(n for n in needed if n not in completed))
    if pending:
        if len(records) + len(pending) > 5 or any(
            r["skill"] in pending for r in records
        ):
            return dict(next_action="stop", branch_reason="required_tool_failed")
        if "report_reader" in pending and "rag_retrieval" in pending:
            pending.remove("rag_retrieval")
        calls = []
        for name in pending:
            owner = next((s["skill_id"] for s in steps if name in s["tools"]), None)
            if name == "rag_retrieval" and any(
                s["skill_id"] == "official/medical-research" for s in steps
            ):
                owner = "official/medical-research"
            query = state["user_input"]
            if name == "rag_retrieval" and "report_reader" in completed:
                topics = [
                    m["name"]
                    for f in state.get("attachments", [])
                    for m in f["metadata"]["report"]["metrics"]
                ]
                query = " ".join(topics) + " 检查指标解读"
            calls.append(
                dict(
                    tool_name=name, skill_id=owner, query=query, purpose="执行必要检查"
                )
            )
        return dict(next_action="call_tool", decision={**calls[0], "calls": calls})
    if state.get("selection_error"):
        return dict(next_action="stop")
    if question:
        return dict(
            next_action="ask_user",
            branch_reason="skill_input",
            assistant_messages=[question],
        )

    management = {
        "official/health-profile": "请在个人档案中核对字段和来源，预览后逐项确认。报告数值请在报告时间线纠正。当前尚未保存。",
        "official/skill-creator": "请打开技能管理，填写触发场景、输入、步骤、输出与停止条件。核对权限差异后再发布。当前尚未发布。",
    }
    roots = state.get("selected_skills", [])
    if (
        roots
        and set(roots) <= management.keys()
        and not needed
        and state["route_result"].primary_label == "general_chat"
    ):
        if state["route_result"].missing_information:
            from .state import available_questions

            question = next(iter(available_questions(state).values()), None)
            if question:
                return dict(
                    next_action="ask_user",
                    branch_reason="skill_input",
                    assistant_messages=[question],
                )
        return dict(
            next_action="ask_user", assistant_messages=[management[k] for k in roots]
        )


def expand(state, parent, child):
    edges = [(p, s["skill_id"]) for s in state["skill_plan"] for p in s["parents"]]
    if (parent, child) in edges:
        raise ValueError("重复加载")
    return plan(
        state["skill_catalog"],
        state["selected_skills"],
        len(state.get("attachments", [])),
        edges + [(parent, child)],
    )


def required_evidence(state):
    """Each explicit research goal and each selected report need their own source."""
    roots = state.get("selected_skills", [])
    by_task = {
        record["result"]["task_id"]: record
        for record in state.get("action_records", [])
        if record["result"].get("task_id")
        and record["result"].get("status") == "succeeded"
        and record["result"].get("skill_name") == record.get("skill")
    }
    research = set()
    reports = {}
    for evidence in state.get("evidences", []):
        record = by_task.get(evidence.metadata.get("task_id"))
        if not record:
            continue
        if (
            record["skill"] in {"rag_retrieval", "web_search"}
            and record.get("skill_id") == "official/medical-research"
        ):
            research.add(evidence.evidence_id)
        if record["skill"] == "report_reader" and evidence.file_id:
            reports.setdefault(evidence.file_id, set()).add(evidence.evidence_id)
    if "official/medical-research" in roots:
        yield research
    if "official/report-analysis" in roots:
        for file in state.get("attachments", []):
            yield reports.get(file["file_id"], set())
