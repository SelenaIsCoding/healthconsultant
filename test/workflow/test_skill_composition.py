import asyncio
from types import SimpleNamespace

import pytest

from backend.skill_runtime.permissions import catalog
from backend.skill_runtime.planner import plan
from backend.schemas import RouterResult
from backend.workflow.autonomous import decide_next_action, execute_action


def test_child_delegation_is_scoped_and_cycles_are_rejected():
    entries = catalog()
    parent = "official/report-analysis"
    child = "official/medical-research"
    steps = plan(entries, [parent, child], 2, [(parent, child)])
    assert len(steps) == 2
    assert steps[1]["parents"] == [parent]
    assert "web_search" not in steps[0]["tools"]
    with pytest.raises(ValueError):
        plan(entries, [parent], 1, [(parent, "official/mental-support")])
    entries[child]["children"] = [parent]
    with pytest.raises(ValueError):
        plan(entries, [parent], 1, [(parent, child), (child, parent)])


def test_report_precedes_research():
    class Pipeline:
        async def run(self, user_query, **kwargs):
            assert user_query == "TG 检查指标解读"
            return SimpleNamespace(queries=[], rag_context="", final_docs=[])

    ids = ["official/report-analysis", "official/medical-research"]
    state = dict(
        skill_plan=plan(catalog(), ids, 1),
        user_input="解读并检索",
        rag_pipeline=Pipeline(),
        route_result=RouterResult(
            primary_label="report_interpretation",
            task_labels=["report_interpretation"],
            risk_level="low",
        ),
        attachments=[
            dict(
                file_id="a",
                metadata=dict(report=dict(metrics=[dict(name="TG", value="1")])),
            )
        ],
    )

    async def scenario():
        for _ in range(2):
            state.update(await decide_next_action(state))
            state.update(await execute_action(state))
        assert [a["skill"] for a in state["action_records"]] == [
            "report_reader",
            "rag_retrieval",
        ]
        from backend.workflow.nodes import validate_evidence
        from backend.skill_runtime.state import skill_outcome

        state.update(await validate_evidence(state))
        steps = skill_outcome(state)["steps"]
        assert [step["result_refs"] for step in steps] == [["E1"], []]
        assert all(
            a["result"]["status"] == "succeeded" for a in state["action_records"]
        )

    asyncio.run(scenario())


@pytest.mark.parametrize("returned", [[], ["other"], ["a"]])
def test_partial_or_wrong_report_success_is_blocked(returned):
    from backend.skill_runtime.planner import next_required

    state = dict(
        user_input="比较",
        attachments=[{"file_id": "a"}, {"file_id": "b"}],
        skill_plan=plan(catalog(), ["official/report-analysis"], 2),
        action_records=[
            dict(
                skill="report_reader",
                query="比较",
                files=["a", "b"],
                result={
                    "skill_name": "report_reader",
                    "status": "succeeded",
                    "output": {
                        "reports": [
                            {"file_id": f, "report": {"metrics": []}} for f in returned
                        ]
                    },
                },
            )
        ],
    )
    assert next_required(state, [])["next_action"] == "stop"


def test_answer_cannot_cite_only_one_of_two_requested_goals(monkeypatch):
    from backend.agents.agent_llm import OpenaiApi
    from backend.schemas import Evidence
    from backend.workflow.autonomous import validate_answer

    async def approve(self, **kwargs):
        return '{"approved":true}'

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", approve)
    roots = ["official/report-analysis", "official/medical-research"]
    state = dict(
        selected_skills=roots,
        skill_plan=plan(catalog(), roots, 1),
        attachments=[dict(file_id="f")],
        route_result=RouterResult(
            primary_label="medical_qa", task_labels=["medical_qa"], risk_level="low"
        ),
        action_records=[
            dict(
                skill=tool,
                skill_id=sid,
                result=dict(task_id=str(i), status="succeeded", skill_name=tool),
            )
            for i, (tool, sid) in enumerate(
                zip(("report_reader", "rag_retrieval"), roots)
            )
        ],
        evidences=[
            Evidence(
                evidence_id="E1",
                source="attachment",
                file_id="f",
                title="报告",
                excerpt="指标",
                metadata={"task_id": "0"},
            ),
            Evidence(
                evidence_id="E2",
                source="knowledge_base",
                title="资料",
                excerpt="合成",
                metadata={"task_id": "1"},
            ),
        ],
        assistant_messages=["报告 [E1]"],
    )
    assert (
        asyncio.run(validate_answer(state))["branch_reason"] == "answer_review_failed"
    )
    state["assistant_messages"] = ["报告 [E1]，资料 [E2]"]
    assert asyncio.run(validate_answer(state)) == {}
