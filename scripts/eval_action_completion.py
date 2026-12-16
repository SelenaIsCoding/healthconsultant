"""Reproduce completion-gate behavior with deterministic decisions, no provider calls.

Run: python -m scripts.eval_action_completion
This isolates current production functions; it is not an end-to-end medical test.
"""

import asyncio
import argparse
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from backend.schemas import ErrorDetail, SkillResult, TaskLabel, TaskStatus
from backend.workflow.autonomous import decide_next_action
from backend.workflow.nodes import route_after_skills


class AnswerDecision:
    async def _aask(self, **kwargs):
        return json.dumps({"action": "answer", "purpose": "synthetic gate probe"})


async def evaluate():
    rows = []
    for skill, label, text, attachments in [
        (
            "report_reader",
            TaskLabel.REPORT_INTERPRETATION,
            "合成报告流程测试",
            [{"file_id": "synthetic-report"}],
        ),
        ("medicine_reader", TaskLabel.MEDICATION_GUIDANCE, "合成药盒识别流程测试", []),
        ("mental_support", TaskLabel.MENTAL_SUPPORT, "合成心理支持流程测试", []),
    ]:
        for attempted_failure in [False, True]:
            records = [
                {
                    "skill": "rag_retrieval",
                    "query": text,
                    "result": {"status": "succeeded"},
                }
            ]
            results = {
                "rag": SkillResult(
                    task_id="rag",
                    skill_name="rag_retrieval",
                    status=TaskStatus.SUCCEEDED,
                    output={},
                )
            }
            if attempted_failure:
                records.append(
                    {"skill": skill, "query": text, "result": {"status": "failed"}}
                )
                results[skill] = SkillResult(
                    task_id=skill,
                    skill_name=skill,
                    status=TaskStatus.FAILED,
                    error=ErrorDetail(
                        code="SYNTHETIC_FAILURE", message="synthetic failure"
                    ),
                )
            state = {
                "user_input": text,
                "attachments": attachments,
                "route_result": SimpleNamespace(
                    primary_label=label, task_labels=[label]
                ),
                "action_records": records,
                "task_results": results,
            }
            with patch("backend.workflow.autonomous.OpenaiApi", AnswerDecision):
                decision = await decide_next_action(state)
            rows.append(
                {
                    "required_skill": skill,
                    "failed_attempt_present": attempted_failure,
                    "next_action": decision["next_action"],
                    "forced_skill": decision.get("decision", {}).get("skill_name"),
                    "result_branch": route_after_skills(state),
                    "premature_answer": decision["next_action"] == "answer",
                }
            )
    return {
        "scope": "isolated production functions with stubbed answer decision; no LLM, database or full graph",
        "cases": rows,
        "failed_required_variants": 3,
        "failed_required_variants_allowing_answer": sum(
            r["premature_answer"] for r in rows if r["failed_attempt_present"]
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", default="eval/architecture/action_completion_after_i1.json"
    )
    args = parser.parse_args()
    result = asyncio.run(evaluate())
    path = Path(args.output)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
