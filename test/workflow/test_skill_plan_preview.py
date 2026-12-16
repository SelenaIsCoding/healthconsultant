import asyncio
import json

import pytest
from backend.agents.agent_llm import OpenaiApi
from backend.skill_runtime.permissions import catalog
from backend.skill_runtime.selector import select_skills
from backend.skill_runtime.state import skill_outcome
from backend.workflow.autonomous import (
    AgentDecision,
    decide_next_action,
    validate_answer,
)
from backend.schemas import RouterResult


def proposal():
    return dict(
        goal="整理记录",
        items=[dict(title="记录"), dict(title="复盘", depends_on=[0])],
        questions=["哪天复盘？"],
    )


@pytest.mark.parametrize("approved", [False, True])
def test_proposal_is_invisible_until_review(monkeypatch, approved):
    async def ask(self, **kwargs):
        data = json.loads(kwargs["prompt"])
        if "answer" in data:
            assert data["plan_draft"]["goal"] == "整理记录"
            return json.dumps({"approved": approved})
        return json.dumps(dict(action="answer", purpose="草稿", plan_draft=proposal()))

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    state = dict(
        user_input="帮我规划",
        skill_catalog=catalog(),
        requested_skills=["official/health-planning"],
        route_result=RouterResult(
            primary_label="general_chat", task_labels=["general_chat"], risk_level="low"
        ),
    )
    state.update(asyncio.run(select_skills(state)))
    state.update(asyncio.run(decide_next_action(state)))
    assert state["next_action"] == "answer"
    assert not skill_outcome(state).get("plan_draft")
    state["assistant_messages"] = ["尚未保存"]
    state.update(asyncio.run(validate_answer(state)))
    outcome = skill_outcome(state)
    if approved:
        assert outcome["plan_draft"]["items"][1]["depends_on"] == [0]
        assert outcome["skill_status"] == "waiting_confirmation"
    else:
        assert not outcome.get("plan_draft")
        assert outcome["skill_status"] == "failed"


@pytest.mark.parametrize(
    "override",
    [
        dict(cloud=True),
        dict(items=[dict(title="伪造", status="completed")]),
        dict(items=[dict(title="递归", depends_on=[0])]),
    ],
)
def test_model_cannot_grant_permissions_or_claim_progress(override):
    with pytest.raises(ValueError):
        AgentDecision(
            action="answer", purpose="草稿", plan_draft={**proposal(), **override}
        )
