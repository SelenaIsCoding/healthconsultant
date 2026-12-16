from backend.schemas import MessagePayload
from backend.skill_runtime.repository import reserve, commit_run, list_runs
from sqlalchemy import text


def test_publish_confirms_only_the_reviewed_creator_run(sessions, skill_client):
    client, user = skill_client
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
            "make",
            "hash",
            MessagePayload(
                content="创建每周运动复盘", requested_skills=["official/skill-creator"]
            ),
        )
        meta = commit_run(db, lease, {"skill_status": "waiting_confirmation"}, {})
    revision = meta["skill_revision"]
    for action in ("pause", "resume"):
        response = client.post(
            f"/api/conversations/c/skill-runs/{meta['skill_run_id']}/actions",
            json=dict(action=action, expected_revision=revision),
        )
        assert response.status_code == 200, response.text
        revision = response.json()["revision"]
    assert response.json()["status"] == "waiting_confirmation"
    draft = client.post(
        "/api/skill-drafts",
        json=dict(
            slug="weekly",
            display_name="每周运动复盘",
            description="周末回顾",
            input="时长",
            output="总结",
            stop="缺少数据",
            actions=["summarize"],
        ),
    ).json()
    path = "/api/skill-drafts/" + draft["id"] + "/publish"
    body = dict(
        preview_digest=draft["preview_digest"],
        expected_revision=0,
        skill_run_id=meta["skill_run_id"],
        skill_revision=revision,
    )
    headers = {"Idempotency-Key": "confirm"}
    assert client.post(
        path, json=dict(body, skill_revision=0), headers=headers
    ).status_code in (409, 422)
    assert client.post(path, json=body, headers=headers).status_code == 200
    with sessions() as db:
        assert not list_runs(db, "a", "c")
