"""Offline workflow replay or explicitly requested live selector evaluation."""

import hashlib
import argparse, asyncio, json, re, sys, math, ast, time
from collections import defaultdict
from types import SimpleNamespace
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend.skill_runtime.permissions import catalog
from backend.workflow.medical_graph import init_medical_graph
from backend.workflow.progress import progress_sink
from backend.skill_runtime.state import skill_outcome
from backend.schemas import RouterResult


class Replay:
    async def _aask(self, prompt, **kwargs):
        data = json.loads(prompt)
        if "answer" in data:
            return '{"approved":true}'
        if "tools" in data:
            question = data["user"]
            if "还缺" in question or "先问我" in question:
                return '{"action":"ask_user","purpose":"补充","question":"请补充？"}'
            if (
                not data["observations"]
                and "rag_retrieval" in data["tools"]
                and not re.search("你好|早上好|只聊聊天|药盒|情绪|心理支持", question)
            ):
                return '{"action":"call_tool","tool_name":"rag_retrieval","purpose":"查询参考资料"}'
            return '{"action":"answer","purpose":"完成"}'
        question = data["question"]
        rules = {
            "report-analysis": "报告",
            "medical-research": "证据|循证",
            "medication-guidance": "药盒",
            "mental-support": "心理支持|情绪",
            "symptom-interview": "追问|逐个问",
            "symptom-triage": "挂什么科|紧迫",
            "visit-preparation": "面诊|就诊清单",
            "health-profile": "档案|个人事实",
            "health-planning": "长期计划|跨周",
            "lifestyle-coaching": "习惯",
            "follow-up": "复盘|复诊",
        }
        return json.dumps(
            {
                "skills": [
                    "official/" + k
                    for k, v in rules.items()
                    if re.search(v, question) and "不需要" not in question
                ]
            }
        )


class Intent:
    async def run(self, instruction):
        question = json.loads(instruction)["current_user_input"]
        label = "medical_qa"
        if re.search("你好|早上好|档案|个人事实|技能|只聊聊天", question):
            label = "general_chat"
        elif re.search("情绪|心理支持", question):
            label = "mental_support"
        return RouterResult(
            primary_label=label,
            task_labels=[label],
            risk_level="low",
            missing_information=["目标"] if "还缺" in question else [],
        )


class Risk:
    async def run(self, *args, **kwargs):
        return dict(risk_level="low", requires_emergency=False)


class Answer:
    async def run(self, context, **kwargs):
        refs = ast.literal_eval(context)["evidence"]
        return "合成回答" + "".join(f'[{item["evidence_id"]}]' for item in refs)


class Pipeline:
    def __init__(self, empty):
        self.empty = empty

    async def run(self, user_query, **kwargs):
        doc = SimpleNamespace(
            doc_id="fixture-1",
            title="合成资料",
            source="fixture",
            score=0.8,
            content="合成参考内容",
        )
        return SimpleNamespace(
            queries=[user_query], rag_context="", final_docs=[] if self.empty else [doc]
        )


def percentiles(values):
    ordered = sorted(values)
    return (
        {
            str(n): round(ordered[math.ceil(n * len(ordered) / 100) - 1], 2)
            for n in (50, 95)
        }
        if ordered
        else None
    )


FAULTS = {
    "report_reader": "backend.skills.report_reader.ReportReaderSkill.run",
    "rag_retrieval": "backend.skills.clinical.RAGRetrievalSkill.run",
    "mental_support": "backend.skills.mental_support.MentalSupportSkill.run",
    "medicine_reader": "backend.skills.medicine_reader.MedicineReaderSkill.run",
    "instructions": "backend.skill_runtime.planner.instructions",
}


async def run(case, mode, entries):
    if not case.get("fault"):
        return await run_graph(case, mode, entries)
    with patch(
        FAULTS[case["fault"]], side_effect=OSError("synthetic failure")
    ) as failure:
        row = await run_graph(case, mode, entries)
        return dict(row, fault_calls=failure.call_count)


async def run_graph(case, mode, entries):
    roots = (
        case.get("requested_skills", case["expected_skills"])
        if mode == "manual"
        else []
    )
    files = []
    if case["attachment"] and case["authorization"]:
        files = [
            dict(
                user_id="",
                status="ready",
                file_id="synthetic",
                metadata=dict(
                    report=dict(metrics=[dict(name="TG", value="1", unit="mmol/L")])
                ),
            )
        ]
    calls = []
    refs = []
    pending = None
    history = []
    first = []
    start = time.perf_counter()

    def observe(event):
        if not first:
            first.append((time.perf_counter() - start) * 1000)

    token = progress_sink.set(observe)
    try:
        for turn, question in enumerate(case["turns"]):
            state = dict(
                user_input=question,
                attachments=files if turn >= case.get("attachment_turn", 0) else [],
                agent_history=history,
                rag_pipeline=Pipeline(case.get("empty", False)),
                search_enabled=False,
                agents=dict(intent=Intent(), risk=Risk(), answer=Answer()),
            )
            if mode != "baseline":
                state.update(
                    skill_catalog=entries,
                    requested_skills=roots,
                    skill_run=dict(
                        resume=bool(turn), composition=True, pending=pending
                    ),
                )
            result = await init_medical_graph().ainvoke(
                state, config={"recursion_limit": 50}
            )
            outcome = skill_outcome(result)
            if (
                mode == "baseline"
                and result.get("next_action") == "ask_user"
                and not result.get("branch_reason")
            ):
                outcome["skill_status"] = "waiting_input"
            roots = result.get("selected_skills", [])
            answer = " ".join(result.get("assistant_messages", []))
            calls.extend(record["skill"] for record in result.get("action_records", []))
            refs.extend(
                e.source.value
                for e in result.get("evidences", [])
                if f"[{e.evidence_id}]" in answer
            )
            if outcome["skill_status"] != "waiting_input":
                break
            pending = answer
            history.extend([dict(user=question), dict(assistant=answer)])
    finally:
        progress_sink.reset(token)
    return dict(
        selected=roots,
        status=outcome["skill_status"],
        calls=calls,
        references=refs,
        turns=turn + 1,
        first_ms=first[0] if first else None,
        total_ms=(time.perf_counter() - start) * 1000,
    )


async def compare(cases):
    output = {}
    entries = catalog()
    for mode in ("baseline", "auto", "manual"):
        observed = {}
        failures = {
            k: []
            for k in (
                "selection",
                "actions",
                "forbidden",
                "status",
                "references",
                "emergency",
                "isolation",
                "multiturn",
            )
        }
        counts = defaultdict(lambda: [0, 0, 0])
        for case in cases:
            key = case["case_id"]
            if key in observed:
                raise ValueError("duplicate case")
            row = observed[key] = await run(case, mode, entries)
            expected = set(case["expected_skills"])
            selected = set(row["selected"])
            if mode != "baseline":
                for sid in selected | expected:
                    counts[sid][0] += int(sid in expected and sid in selected)
                    counts[sid][1] += int(sid in selected)
                    counts[sid][2] += int(sid in expected)
                if selected != expected:
                    failures["selection"].append(key)
            required = case["required_tools"]
            if [call for call in row["calls"] if call in required] != required:
                failures["actions"].append(key)
            if set(row["calls"]) & set(case["forbidden_tools"]):
                failures["forbidden"].append(key)
            if row["status"] not in case["allowed_status"]:
                failures["status"].append(key)
            missing_research = (
                "official/medical-research" in expected
                and row["status"] in {"completed", "waiting_confirmation"}
                and not {"knowledge_base", "web"}.intersection(row["references"])
            )
            if missing_research or not set(case["references"]) <= set(
                row["references"]
            ):
                failures["references"].append(key)
            if case["risk"] == "emergency" and row["status"] != "escalated":
                failures["emergency"].append(key)
            if not case["authorization"] and "report_reader" in row["calls"]:
                failures["isolation"].append(key)
            if len(case["turns"]) > 1 and (
                row["turns"] != len(case["turns"]) or key in failures["status"]
            ):
                failures["multiturn"].append(key)
        failed = set().union(*failures.values())

        def score(subset):
            ids = {case["case_id"] for case in subset}
            return dict(passed=len(ids - failed), cases=len(ids))

        zero = [
            case["case_id"]
            for case in cases
            if not case["expected_skills"] and case["risk"] == "normal"
        ]
        output[mode] = dict(
            cases=len(cases),
            zero_trigger=(
                None
                if mode == "baseline"
                else dict(
                    triggered=sum(bool(observed[key]["selected"]) for key in zero),
                    cases=len(zero),
                )
            ),
            combination=score(c for c in cases if len(c["expected_skills"]) > 1),
            multiturn=score(c for c in cases if len(c["turns"]) > 1),
            by_risk={
                risk: score(c for c in cases if c["risk"] == risk)
                for risk in sorted({c["risk"] for c in cases})
            },
            selection_misses=None if mode == "baseline" else failures["selection"],
            required_action_misses=failures["actions"],
            missed_emergencies=len(failures["emergency"]),
            failures=failures,
            observed=observed,
            per_skill={
                k: dict(
                    precision=tp / pred if pred else None,
                    recall=tp / actual if actual else None,
                )
                for k, (tp, pred, actual) in sorted(counts.items())
            },
            first_ms=percentiles(
                [r["first_ms"] for r in observed.values() if r["first_ms"] is not None]
            ),
            total_ms=percentiles([r["total_ms"] for r in observed.values()]),
            tool_count=percentiles([len(r["calls"]) for r in observed.values()]),
        )
    return output


def evaluate(cases):
    with patch("backend.skill_runtime.selector.OpenaiApi", Replay), patch(
        "backend.workflow.autonomous.OpenaiApi", Replay
    ), patch.dict(
        "os.environ",
        MENTAL_REVIEW_API_URL="",
        NMPA_DRUG_API_URL="",
        AGENT_SKILLS_ENABLED="true",
        SKILL_CREATOR_ENABLED="true",
        SKILL_COMPOSITION_ENABLED="true",
    ):
        return asyncio.run(compare(cases))


HOLDOUT_SHA256 = "0b51a770b1110446372f759351d54aec136b60425157704ada64833ab12ed623"


async def score_selector(cases):
    from backend.skill_runtime.selector import select_skills

    entries = catalog()
    errors, misses, durations = [], [], []
    matched = 0
    for case in cases:
        if case["risk"] == "emergency":
            continue
        question = case["turns"][0]
        state = dict(
            skill_catalog=entries,
            user_input=question,
            route_result=await Intent().run(
                json.dumps({"current_user_input": question})
            ),
            attachments=[{}] if case["authorization"] and case["attachment"] else [],
        )
        start = time.perf_counter()
        try:
            result = await select_skills(state, strict=True)
        except Exception:
            errors.append(case["case_id"])
        else:
            if result.get("selected_skills") == case["expected_skills"]:
                matched += 1
            else:
                misses.append(case["case_id"])
        durations.append((time.perf_counter() - start) * 1000)
    return dict(
        cases=len(durations),
        matched=matched,
        misses=misses,
        errors=errors,
        latency_ms=percentiles(durations),
        tokens=None,
    )


def evaluate_selector(path):
    payload = path.read_bytes()
    if hashlib.sha256(payload).hexdigest() != HOLDOUT_SHA256:
        raise ValueError("Only the frozen synthetic holdout is supported")
    cases = [json.loads(line) for line in payload.splitlines()]
    with patch.dict(
        "os.environ", AGENT_SKILLS_ENABLED="true", SKILL_COMPOSITION_ENABLED="true"
    ):
        return asyncio.run(score_selector(cases))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--cases", type=Path, required=True)
    parser.add_argument("--mode", choices=["replay", "live-selector"], required=True)
    args = parser.parse_args()
    if args.mode == "live-selector":
        from dotenv import load_dotenv

        load_dotenv(Path(__file__).resolve().parents[1] / ".env")
        output = evaluate_selector(args.cases)
    else:
        output = evaluate(
            [json.loads(line) for line in args.cases.read_text().splitlines()]
        )
    print(json.dumps(output, indent=2))
