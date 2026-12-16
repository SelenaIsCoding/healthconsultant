import pytest


@pytest.mark.parametrize(
    "path,data",
    [
        (
            "plans",
            dict(
                goal="散步",
                items=[dict(title="记录"), dict(title="复盘", depends_on=[0])],
            ),
        ),
        ("facts", dict(field="preference", value="散步")),
    ],
)
def test_preview_and_commit_cannot_cross_owners(skill_client, path, data):
    client, identity = skill_client
    url = "/api/health-" + path
    preview = client.post(url + "/preview", json=data).json()
    assert client.get(url).json() == []
    headers = {"Idempotency-Key": "save"}
    payload = dict(data, preview_digest=preview["preview_digest"])
    result = client.post(url, json=payload, headers=headers)
    assert result.status_code == 200, result.text
    assert client.post(url, json=payload, headers=headers).json() == result.json()
    assert len(client.get(url).json()) == 1
    target = url + "/" + result.json()["id"]
    if path == "plans":
        assert not client.get(target).json()["items"][1]["available"]
        data["items"][1]["status"] = "completed"
        assert client.post(url + "/preview", json=data).status_code == 422
    identity["user_id"] = "b"
    assert client.get(url).json() == []
    assert client.get(target).status_code == 404


def test_private_lifecycle(skill_client, sessions, monkeypatch):
    from sqlalchemy import text
    from backend.schemas import MessagePayload
    from backend.skill_runtime.repository import reserve, commit_run

    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "true")
    client, user = skill_client
    data = dict(
        slug="weekly-review",
        display_name="每周运动复盘",
        description="每周运动复盘",
        input="运动时长",
        output="摘要",
        stop="无记录时停止",
        actions=["summarize"],
        children=["official/follow-up"],
    )
    url = "/api/skill-drafts"
    for bad in [
        {"tools": ["shell"]},
        {"children": ["user/other"]},
        {"slug": "report-analysis"},
    ]:
        assert client.post(url, json={**data, **bad}).status_code in (404, 422)
    for i in (1, 2):
        draft = client.post(url, json=data).json()
        path = url + "/" + draft["id"] + "/publish"
        body = dict(expected_revision=i - 1, preview_digest=draft["preview_digest"])
        kwargs = dict(headers={"Idempotency-Key": str(i)}, json=body)
        result = client.post(path, **kwargs)
        assert result.status_code == 200, result.text
        assert result.json()["revision"] == i
        data.update(
            skill_id=result.json()["id"], expected_revision=i, output="进度摘要"
        )
        if i == 1:
            key = "user/" + data["skill_id"]
            with sessions.begin() as db:
                db.execute(
                    text(
                        "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('v','a','','')"
                    )
                )
                lease = reserve(
                    db,
                    "a",
                    "v",
                    "start",
                    "h1",
                    MessagePayload(content="复盘", requested_skills=[key]),
                )
                meta = commit_run(
                    db,
                    lease,
                    dict(skill_status="waiting_input", messages=["请补充记录"]),
                    {},
                )
    with sessions.begin() as db:
        resumed = reserve(
            db,
            "a",
            "v",
            "continue",
            "h2",
            MessagePayload(
                content="本周有三次记录",
                skill_run_id=meta["skill_run_id"],
                expected_revision=meta["skill_revision"],
            ),
        )
        pinned = resumed["context"]["skill_catalog"][key]
        assert pinned["version"] == "1"
        assert pinned["definition"]["output"] == "摘要"
        commit_run(db, resumed, dict(skill_status="completed"), {})
    skill = "/api/skills/user/" + data["skill_id"]
    assert client.get(skill).json()["definition"]["output"] == "进度摘要"
    v1 = client.get(skill + "/versions").json()[-1]
    kwargs = dict(
        json=dict(version=1, expected_revision=2, preview_digest=v1["preview_digest"]),
        headers={"Idempotency-Key": "roll"},
    )
    for _ in range(2):
        assert client.post(skill + "/rollback", **kwargs).json()["revision"] == 3
    assert client.get(skill).json()["definition"]["output"] == "摘要"
    user["user_id"] = "b"
    assert client.get(skill).status_code == 404


@pytest.mark.parametrize("change", ["correction", "delete", "revoke", "withdraw"])
def test_source_change_invalidates_only_linked_plan(sessions, skill_client, change):
    from sqlalchemy import text
    from backend.schemas import MessagePayload
    from backend.skill_runtime.repository import reserve, commit_run

    client, _ = skill_client
    with sessions.begin() as db:
        db.execute(text("UPDATE users SET cloud_reports=true WHERE user_id='a'"))
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','',''),('other','a','','')"
            )
        )
        db.execute(
            text(
                """INSERT INTO files(file_id,user_id,name,mime_type,size_bytes,expires_at,created_at,status,metadata)
            VALUES('f','a','','',1,'2099-01-01','','ready','{}')"""
            )
        )
        lease = reserve(
            db,
            "a",
            "c",
            "first",
            "h1",
            MessagePayload(
                content="制定目标",
                requested_skills=["official/health-planning"],
                file_ids=["f"],
            ),
        )
        result = dict(skill_status="waiting_confirmation")
        if change == "withdraw":
            db.execute(
                text(
                    """INSERT INTO documents(id,knowledge_base_id,filename,file_path,parse_status,embedding_status,chunk_count)
                VALUES ('doc','ka','synthetic','synthetic','completed','completed',1)"""
                )
            )
            version = db.scalar(
                text(
                    """INSERT INTO source_versions(document_id,version_no,title,source_type,status,parser_version)
                VALUES('doc',1,'synthetic','test','active','test') RETURNING id"""
                )
            )
            result["sources"] = [dict(version_id=str(version))]
        meta = commit_run(db, lease, result, {} if change == "withdraw" else {"f": 0})
    url = "/api/health-plans"

    def create(key, **extra):
        data = dict(goal="记录运动", items=[dict(title="记录")], cloud=True, **extra)
        preview = client.post(url + "/preview", json=data)
        assert preview.status_code == 200, preview.text
        saved = client.post(
            url,
            json=dict(data, preview_digest=preview.json()["preview_digest"]),
            headers={"Idempotency-Key": key},
        )
        assert saved.status_code == 200, saved.text
        return saved.json()["id"]

    independent = create("self")
    linked = create(
        "linked",
        skill_run_id=meta["skill_run_id"],
        skill_revision=meta["skill_revision"],
    )
    with sessions.begin() as db:
        reserve(
            db,
            "a",
            "other",
            "second",
            "h2",
            MessagePayload(content="继续", plan_id=linked),
        )
        db.execute(
            text(
                {
                    "withdraw": "UPDATE source_versions SET status='withdrawn' WHERE document_id='doc'",
                    "revoke": "UPDATE users SET cloud_reports=false WHERE user_id='a'",
                    "delete": "DELETE FROM files WHERE file_id='f'",
                    "correction": "INSERT INTO report_corrections(file_id,metric,revision,value) VALUES('f',0,1,'2')",
                }[change]
            )
        )
    plan = client.get(url + "/" + linked).json()
    assert plan["status"] == "paused" and not plan["cloud"]
    assert plan["needs_review"] and plan["revision"] == 2
    assert not plan["decisions"]
    assert client.get(url + "/" + independent).json()["cloud"]
    with sessions() as db:
        assert (
            db.scalar(
                text("SELECT status FROM skill_runs WHERE conversation_id='other'")
            )
            == "cancelled"
        )


def test_plan_concurrent_confirmation_and_cascade(sessions, skill_client):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    from sqlalchemy import text

    client, identity = skill_client
    url = "/api/health-plans"
    data = dict(
        goal="散步", items=[dict(title="记录"), dict(title="复盘", depends_on=[0])]
    )

    def preview(body):
        response = client.post(url + "/preview", json=body)
        assert response.status_code == 200, response.text
        return dict(body, preview_digest=response.json()["preview_digest"])

    preview(data)
    assert not client.get(url).json()
    created = client.post(
        url, json=preview(data), headers={"Idempotency-Key": "create"}
    ).json()
    path = url + "/" + created["id"]
    data.update(id=created["id"], expected_revision=1)
    data["items"][0]["status"] = "completed"
    changes = [preview(dict(data, goal=goal)) for goal in ("散步 A", "散步 B")]
    barrier = Barrier(2, timeout=5)

    def confirm(i):
        barrier.wait()
        return client.patch(
            path, json=changes[i], headers={"Idempotency-Key": f"edit-{i}"}
        ).status_code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(confirm, range(2))) == [200, 409]
    result = client.get(path).json()
    assert result["revision"] == 2 and len(result["decisions"]) == 2
    assert result["items"][1]["available"]
    identity["user_id"] = "b"
    assert (
        client.patch(
            path, json=changes[0], headers={"Idempotency-Key": "other"}
        ).status_code
        == 404
    )
    identity["user_id"] = "a"
    assert (
        client.delete(
            path + "?expected_revision=2", headers={"Idempotency-Key": "remove"}
        ).status_code
        == 200
    )
    with sessions() as db:
        for table in ("plan_items", "plan_decisions"):
            assert (
                db.scalar(
                    text(f"SELECT count(*) FROM {table} WHERE plan_id=:id"), created
                )
                == 0
            )


def test_rollback_keeps_plan_corrections_and_revocation_available(
    skill_client, monkeypatch
):
    client, _ = skill_client
    url = "/api/health-plans"
    data = dict(goal="调整习惯", cloud=True, items=[dict(title="记录")])
    preview = client.post(url + "/preview", json=data).json()
    saved = client.post(
        url,
        json=dict(data, preview_digest=preview["preview_digest"]),
        headers={"Idempotency-Key": "create"},
    ).json()
    monkeypatch.setenv("SKILL_PLANS_ENABLED", "false")
    assert client.post(url + "/preview", json=data).status_code == 409
    data.update(id=saved["id"], expected_revision=1, goal="调整作息", cloud=False)
    assert (
        client.post(
            url + "/preview",
            json=dict(data, items=[dict(title="记录", status="completed")]),
        ).status_code
        == 409
    )
    correction = client.post(url + "/preview", json=data)
    assert correction.status_code == 200, correction.text
    path = url + "/" + saved["id"]
    result = client.patch(
        path,
        json=dict(data, preview_digest=correction.json()["preview_digest"]),
        headers={"Idempotency-Key": "revoke"},
    )
    assert result.status_code == 200, result.text
    assert not client.get(path).json()["cloud"]
    assert (
        client.post(
            url + "/preview", json=dict(data, expected_revision=2, cloud=True)
        ).status_code
        == 409
    )


def test_stale_plan_selection_cannot_forward_new_contents(sessions, skill_client):
    from backend.schemas import MessagePayload
    from backend.skill_runtime.repository import reserve
    from fastapi import HTTPException
    from sqlalchemy import text

    client, _ = skill_client
    url = "/api/health-plans"
    data = dict(goal="目标一", items=[dict(title="步骤")], cloud=True)
    for revision in (0, 1):
        preview = client.post(url + "/preview", json=data).json()
        saved = client.request(
            "PATCH" if revision else "POST",
            url + "/" + data["id"] if revision else url,
            json=dict(data, preview_digest=preview["preview_digest"]),
            headers={"Idempotency-Key": str(revision)},
        )
        assert saved.status_code == 200, saved.text
        data.update(id=saved.json()["id"], expected_revision=1, goal="目标二")
    with sessions.begin() as db:
        db.execute(
            text(
                "INSERT INTO conversations(conversation_id,user_id,created_at,updated_at) VALUES('c','a','','')"
            )
        )
    with pytest.raises(HTTPException) as rejected, sessions.begin() as db:
        reserve(
            db,
            "a",
            "c",
            "req",
            "digest",
            MessagePayload(content="继续", plan_id=data["id"], plan_revision=1),
        )
    assert rejected.value.status_code == 409


def test_separate_confirmations_survive_pause_without_reopening_finished_steps(
    sessions, skill_client, monkeypatch
):
    from sqlalchemy import text
    from backend.schemas import MessagePayload, RunAction
    from backend.skill_runtime.repository import reserve, commit_run, list_runs, control

    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "true")
    client, _ = skill_client
    roots = [
        "official/medical-research",
        "official/health-profile",
        "official/health-planning",
    ]
    draft = dict(goal="运动记录", items=[dict(title="整理")])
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
            "combo",
            "h",
            MessagePayload(content="整理", requested_skills=roots),
        )
        meta = commit_run(
            db, lease, dict(skill_status="waiting_confirmation", plan_draft=draft), {}
        )
    rid = meta["skill_run_id"]

    def statuses(db):
        return dict(
            db.execute(
                text("SELECT skill_id,status FROM skill_run_steps WHERE run_id=:r"),
                dict(r=rid),
            ).all()
        )

    def confirm(kind, revision, body):
        path = "/api/health-" + kind
        body = dict(body, skill_run_id=rid, skill_revision=revision)
        preview = client.post(path + "/preview", json=body)
        assert preview.status_code == 200, preview.text
        result = client.post(
            path,
            json=dict(body, preview_digest=preview.json()["preview_digest"]),
            headers={"Idempotency-Key": kind},
        )
        assert result.status_code == 200, result.text

    with sessions() as db:
        assert statuses(db)[roots[0]] == "completed"
    confirm("facts", meta["skill_revision"], dict(field="preference", value="散步"))
    with sessions.begin() as db:
        pending = list_runs(db, "a", "c")[0]
        assert pending["confirmations"] == ["plans"]
        for action in ("pause", "resume"):
            pending = control(
                db,
                "a",
                "c",
                rid,
                RunAction(action=action, expected_revision=pending["revision"]),
            )
    with sessions() as db:
        assert statuses(db) == {
            roots[0]: "completed",
            roots[1]: "completed",
            roots[2]: "waiting_confirmation",
        }
        current = list_runs(db, "a", "c")[0]
        assert current["plan_draft"]["goal"] == draft["goal"]
    confirm("plans", current["revision"], draft)
    with sessions() as db:
        assert set(statuses(db).values()) == {"completed"}
        assert not list_runs(db, "a", "c")
