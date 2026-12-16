import pytest
from sqlalchemy import text
from fastapi import HTTPException
from backend.schemas import MessagePayload, RunAction
from backend.skill_runtime.repository import reserve, commit_run, control, list_runs


def test_duplicate_inflight_pause_and_late_commit(sessions, monkeypatch):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
    payload = MessagePayload(
        content="解读", requested_skills=["official/report-analysis"]
    )
    args = ("a", "c", "k", "hash", payload)
    with sessions.begin() as db:
        lease = reserve(db, *args)
    with sessions.begin() as db:
        assert reserve(db, *args)["in_progress"]
        run = list_runs(db, "a", "c")[0]
        assert not list_runs(db, "b", "c")
        control(
            db,
            "a",
            "c",
            run["skill_run_id"],
            RunAction(action="cancel", expected_revision=run["revision"]),
        )
    with pytest.raises(HTTPException) as exc, sessions.begin() as db:
        commit_run(
            db,
            lease,
            {"selected_skills": payload.requested_skills, "skill_status": "completed"},
            {},
        )
    assert exc.value.status_code == 409


def test_pause_stops_the_next_tool_before_it_starts(sessions, monkeypatch):
    import asyncio
    from backend.skill_runtime.repository import check_lease
    from backend.workflow.progress import track_node, turn_guard

    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        lease = reserve(db, "a", "c", "k", "hash", MessagePayload(content="test"))
    calls = []

    async def step(state):
        calls.append("started")
        return {}

    token = turn_guard.set(lambda state: check_lease(sessions, lease, state))
    try:
        asyncio.run(track_node("decide", step)({}))
        with sessions.begin() as db:
            control(
                db,
                "a",
                "c",
                lease["r"],
                RunAction(action="pause", expected_revision=lease["v"]),
            )
        with pytest.raises(HTTPException) as exc:
            asyncio.run(track_node("execute_action", step)({}))
        assert exc.value.status_code == 409
        assert calls == ["started"]
    finally:
        turn_guard.reset(token)


def test_only_matching_server_review_can_release_a_pending_run(
    sessions, skill_client, monkeypatch
):
    from backend.skills.mental_support import HttpProfessionalReviewer
    from backend.skill_runtime.state import skill_outcome

    client, identity = skill_client
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        lease = reserve(
            db,
            "a",
            "c",
            "review",
            "hash",
            MessagePayload(
                content="合成测试", requested_skills=["official/mental-support"]
            ),
        )
        result = skill_outcome(
            dict(
                requested_skills=["official/mental-support"],
                branch_reason="professional_review_pending",
                action_records=[
                    dict(
                        skill="mental_support",
                        result=dict(
                            output=dict(
                                professional_review=dict(
                                    status="pending", review_id="ticket-a"
                                )
                            )
                        ),
                    )
                ],
            )
        )
        meta = commit_run(db, lease, result, {})
    path = "/api/conversations/c/skill-runs/" + meta["skill_run_id"] + "/actions"
    body = dict(action="check_review", expected_revision=meta["skill_revision"])
    assert client.post(path, json=dict(body, action="resume")).status_code == 409
    assert client.post(path, json=dict(body, status="approved")).status_code == 422
    replies = iter(
        [
            dict(status="approved", reviewed_by="professional", review_id="other"),
            dict(status="approved", review_id="ticket-a"),
            dict(status="approved", reviewed_by="professional", review_id="ticket-a"),
        ]
    )

    async def review(self, data):
        assert data == {"review_id": "ticket-a"}
        return next(replies)

    monkeypatch.setattr(HttpProfessionalReviewer, "review", review)
    identity["user_id"] = "b"
    assert client.post(path, json=body).status_code == 404
    identity["user_id"] = "a"
    for _ in range(2):
        assert client.post(path, json=body).status_code == 409
    response = client.post(path, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "waiting_input"
    assert client.post(path, json=body).status_code == 409


def test_missing_report_on_natural_reply_releases_provisional_run(
    sessions, monkeypatch
):
    from backend.schemas import RouterResult
    from backend.skill_runtime.repository import check_lease

    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        db.execute(text("UPDATE users SET cloud_reports=true WHERE user_id='a'"))
        db.execute(
            text(
                """INSERT INTO files(file_id,user_id,name,mime_type,size_bytes,expires_at,created_at,status,metadata)
            VALUES('f','a','','',1,'2099-01-01','','ready','{}')"""
            )
        )
        first = reserve(
            db,
            "a",
            "c",
            "start",
            "h1",
            MessagePayload(
                content="制定计划",
                file_ids=["f"],
                requested_skills=["official/health-planning"],
            ),
        )
        meta = commit_run(
            db,
            first,
            dict(skill_status="waiting_input", messages=["你的目标是什么？"]),
            {"f": 0},
        )
    with sessions.begin() as db:
        provisional = reserve(
            db, "a", "c", "reply", "h2", MessagePayload(content="散步")
        )
        provisional["files"] = {}
    route = RouterResult(
        primary_label="general_chat",
        task_labels=["general_chat"],
        risk_level="low",
        input_type="clarification_response",
    )
    with pytest.raises(HTTPException) as rejected:
        check_lease(sessions, provisional, dict(route_result=route))
    assert rejected.value.status_code == 409
    with sessions.begin() as db:
        runs = list_runs(db, "a", "c")
        assert len(runs) == 1
        assert runs[0]["status"] == "waiting_input"
        assert runs[0]["file_ids"] == ["f"]
        assert list_runs(db, "b", "c") == []
        retry = reserve(
            db,
            "a",
            "c",
            "retry",
            "h3",
            MessagePayload(
                content="散步",
                file_ids=["f"],
                skill_run_id=meta["skill_run_id"],
                expected_revision=runs[0]["revision"],
            ),
        )
        assert retry["context"]["skill_run"]["pending"] == "你的目标是什么？"


def test_expired_run_can_resume_after_refresh_and_reject_late_commit(
    sessions, monkeypatch
):
    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        old = reserve(
            db,
            "a",
            "c",
            "first",
            "h1",
            MessagePayload(content="复盘", requested_skills=["official/follow-up"]),
        )

    def resume(db):
        return control(
            db,
            "a",
            "c",
            old["r"],
            RunAction(action="resume", expected_revision=old["v"]),
        )

    with pytest.raises(HTTPException), sessions.begin() as db:
        resume(db)
    with sessions.begin() as db:
        db.execute(
            text(
                "UPDATE skill_runs SET lease_until=now()-interval '1 second' WHERE id=:r"
            ),
            old,
        )
        assert list_runs(db, "a", "c")[0]["expired"]
        current = resume(db)
        assert current["status"] == "waiting_input"
        assert (
            db.scalar(text("SELECT status FROM skill_requests WHERE run_id=:r"), old)
            == "cancelled"
        )
        new = reserve(
            db,
            "a",
            "c",
            "second",
            "h2",
            MessagePayload(
                content="补充变化",
                skill_run_id=old["r"],
                expected_revision=current["revision"],
            ),
        )
        assert new["context"]["requested_skills"] == ["official/follow-up"]
    with pytest.raises(HTTPException) as exc, sessions.begin() as db:
        commit_run(db, old, dict(skill_status="completed"), {})
    assert exc.value.status_code == 409
    with sessions.begin() as db:
        commit_run(db, new, dict(skill_status="completed"), {})


@pytest.mark.parametrize("natural", [False, True])
def test_resume_restores_only_loaded_children(sessions, monkeypatch, natural):
    import asyncio
    from backend.skill_runtime.planner import plan
    from backend.skill_runtime.selector import select_skills
    from backend.skill_runtime.repository import resume_reply
    from backend.skill_runtime.state import skill_outcome

    monkeypatch.setenv("AGENT_SKILLS_ENABLED", "true")
    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "true")
    root = "official/health-planning"
    child = "official/medical-research"
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
        lease = reserve(
            db,
            "a",
            "c",
            "first",
            "h1",
            MessagePayload(content="规划", requested_skills=[root]),
        )
        steps = plan(lease["context"]["skill_catalog"], [root], 0, [(root, child)])
        outcome = skill_outcome(
            dict(selected_skills=[root], skill_plan=steps, branch_reason="skill_input")
        )
        meta = commit_run(db, lease, dict(outcome, messages=["目标是什么？"]), {})
    fields = (
        {}
        if natural
        else dict(
            skill_run_id=meta["skill_run_id"], expected_revision=meta["skill_revision"]
        )
    )
    with sessions.begin() as db:
        retry = reserve(
            db, "a", "c", "next", "h2", MessagePayload(content="记录运动", **fields)
        )
    retry["files"] = {}
    context = resume_reply(sessions, retry) if natural else retry["context"]
    loaded = asyncio.run(select_skills(context))["skill_plan"]
    assert [(step["skill_id"], step["parents"]) for step in loaded] == [
        (root, []),
        (child, [root]),
    ]
