import asyncio
import pytest
from backend.schemas import RouterResult, MessagePayload
from backend.skill_runtime.selector import select_skills
from backend.skill_runtime.permissions import catalog
from backend.workflow.autonomous import decide_next_action, execute_action
from backend.agents.agent_llm import OpenaiApi


@pytest.mark.parametrize("manual", [True, False])
def test_selected_report_actually_reads_current_attachment_once(monkeypatch, manual):
    async def ask(self, **kwargs):
        if "candidates" in kwargs["prompt"]:
            assert "完成条件" not in kwargs["prompt"]
            return '{"skills":["official/report-analysis"]}'
        return '{"action":"answer","purpose":"done"}'

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    selected = ["official/report-analysis"]
    state = dict(
        user_input="解读报告",
        requested_skills=selected if manual else [],
        skill_catalog=catalog(),
        rag_pipeline=None,
        attachments=[
            dict(
                file_id="r",
                metadata=dict(report=dict(metrics=[dict(name="TG", value="1")])),
            )
        ],
        route_result=RouterResult(
            primary_label="report_interpretation",
            task_labels=["report_interpretation"],
            risk_level="low",
        ),
    )

    async def run():
        state.update(await select_skills(state))
        assert state["selection_source"] == ("manual" if manual else "auto")
        state.update(await decide_next_action(state))
        state.update(await execute_action(state))
        assert [r["skill"] for r in state["action_records"]] == ["report_reader"]
        assert (await decide_next_action(state))["next_action"] == "answer"

    asyncio.run(run())


def test_no_duplicated_selections_or_malformed_resume():
    for fields in [
        dict(requested_skills=["official/report-analysis"] * 2),
        dict(skill_run_id="bad"),
        dict(expected_revision=1),
        dict(user_id="other"),
    ]:
        with pytest.raises(ValueError):
            MessagePayload(content="x", **fields)


def test_nonclinical_profile_draft_stops_for_confirmation_without_model():
    from backend.skill_runtime.state import skill_outcome

    state = dict(
        user_input="请记住我的偏好",
        requested_skills=["official/health-profile"],
        skill_catalog=catalog(),
        route_result=RouterResult(
            primary_label="general_chat", task_labels=["general_chat"], risk_level="low"
        ),
    )
    state.update(asyncio.run(select_skills(state)))
    state.update(asyncio.run(decide_next_action(state)))
    assert state["next_action"] == "ask_user"
    assert skill_outcome(state)["skill_status"] == "waiting_confirmation"


def test_interview_does_not_repeat_or_echo_model_text(monkeypatch):
    async def ask(self, **kwargs):
        return '{"action":"ask_user","purpose":"补充","question_field":"duration","question":"不可信文本"}'

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    state = dict(
        user_input="想梳理一下情况",
        requested_skills=["official/symptom-interview"],
        skill_catalog=catalog(),
        route_result=RouterResult(
            primary_label="general_chat", task_labels=["general_chat"], risk_level="low"
        ),
    )
    state.update(asyncio.run(select_skills(state)))
    first = asyncio.run(decide_next_action(state))
    assert first["assistant_messages"] == ["这种情况持续多久了？"]
    state.update(user_input="三天", skill_run={"asked_fields": ["duration"]})
    second = asyncio.run(decide_next_action(state))
    assert second["next_action"] == "ask_user"
    assert len(second["assistant_messages"]) == 1
    assert second["assistant_messages"] != first["assistant_messages"]
    assert "不可信文本" not in second["assistant_messages"][0]


@pytest.mark.parametrize("name", ["health-profile", "skill-creator"])
def test_missing_management_input_precedes_confirmation(monkeypatch, name):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("SKILL_CREATOR_ENABLED", "true")
    from backend.skill_runtime.state import skill_outcome

    state = dict(
        user_input="我还需要补充什么？",
        requested_skills=["official/" + name],
        skill_catalog=catalog(),
        route_result=RouterResult(
            primary_label="general_chat",
            task_labels=["general_chat"],
            risk_level="low",
            missing_information=["不可信文本"],
        ),
    )
    state.update(asyncio.run(select_skills(state)))
    state.update(asyncio.run(decide_next_action(state)))
    assert skill_outcome(state)["skill_status"] == "waiting_input"
    assert len(state["assistant_messages"]) == 1
    assert "不可信文本" not in state["assistant_messages"][0]
