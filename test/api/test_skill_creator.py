"""Private drafts are not executable capabilities."""

import psycopg
from fastapi.testclient import TestClient
from backend.app import app


def test_weekly_review_draft_is_scoped_expiring_and_template_restricted(
    postgres_url, monkeypatch
):
    for flag in ("AGENT_SKILLS", "SKILL_CREATOR"):
        monkeypatch.setenv(flag + "_ENABLED", "true")
    monkeypatch.setenv("SKILL_COMPOSITION_ENABLED", "false")
    with TestClient(app) as client:

        def auth(name):
            result = client.post(
                "/api/auth/register",
                json=dict(username=name, password="synthetic-pass"),
            ).json()
            return {"Authorization": "Bearer " + result["access_token"]}

        owner, other = auth("weekly-owner"), auth("weekly-other")
        path = "/api/skill-drafts"
        data = dict(
            slug="weekly-review",
            display_name="每周运动复盘",
            description="每周回顾",
            input="运动记录",
            actions=["summarize"],
            output="周报",
            stop="缺少记录",
            template="weekly-review",
        )
        catalog = client.get("/api/skills", headers=owner).json()
        assert "weekly-review" in catalog["creator_options"]["templates"]
        assert not catalog["creator_options"]["children"]
        for extra in (
            dict(template="../untrusted"),
            dict(children=["official/follow-up"]),
            dict(display_name="官方/每周复盘"),
        ):
            assert (
                client.post(path, headers=owner, json={**data, **extra}).status_code
                == 422
            )

        def draft():
            response = client.post(path, headers=owner, json=data)
            assert response.status_code == 200, response.text
            preview = response.json()
            assert "本周记录" in preview["markdown"]
            return path + "/" + preview["id"], dict(
                expected_revision=0, preview_digest=preview["preview_digest"]
            )

        url, body = draft()
        assert client.get(url, headers=other).status_code == 404
        assert not any(
            s["origin"] == "user"
            for s in client.get("/api/skills", headers=owner).json()["skills"]
        )
        assert client.delete(url, headers=owner).status_code == 200
        assert client.get(url, headers=owner).status_code == 404
        url, body = draft()
        confirm = {**owner, "Idempotency-Key": "publish"}
        assert (
            client.post(
                url + "/publish", headers=confirm, json=dict(body, preview_digest="bad")
            ).status_code
            == 409
        )
        with psycopg.connect(postgres_url) as db:
            db.execute(
                "UPDATE skill_drafts SET expires_at=now()-interval '1 second' WHERE id=%s",
                (url.split("/")[-1],),
            )
        assert (
            client.post(url + "/publish", headers=confirm, json=body).status_code == 404
        )
        url, body = draft()
        result = client.post(url + "/publish", headers=confirm, json=body)
        assert result.status_code == 200, result.text
        sid = "/api/skills/user/" + result.json()["id"]
        assert client.get(sid, headers=other).status_code == 404
        assert (
            client.get(sid, headers=owner).json()["definition"]["template"]
            == "weekly-review"
        )
