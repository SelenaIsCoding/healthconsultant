from uuid import UUID
from sqlalchemy import text
from fastapi import APIRouter, Depends, HTTPException
from backend.api.knowledge_routes import factory, get_current_user
from backend.api.routes import require_conversation
from backend.schemas import SkillPreferences, RunAction
from backend.skill_runtime.permissions import (
    catalog,
    capabilities,
    allowed,
    authorized_tools,
)
from backend.skill_runtime.templates import TEMPLATES
from backend.skill_runtime.repository import list_runs, control

router = APIRouter(prefix="/api")


def public(item):
    return {
        k: v
        for k, v in item.items()
        if k not in {"definition", "digest", "tools", "children", "resources"}
    }


@router.get("/skills")
def skills(user=Depends(get_current_user)):
    with factory()() as db:
        entries = catalog(db, user["user_id"])
        flags = capabilities()
        options = {}
        if flags["creator"]:
            options = dict(
                templates=TEMPLATES,
                tools=sorted(authorized_tools(entries) - {"web_search"}),
                children=[
                    key
                    for key, item in entries.items()
                    if flags["composition"]
                    and item["origin"] == "official"
                    and item["invocation"] == "both"
                    and allowed(item)
                ],
            )
        return dict(
            capabilities=flags,
            creator_options=options,
            skills=[
                dict(public(item), selectable=allowed(item))
                for item in entries.values()
            ],
        )


def lookup(db, u, key):
    items = catalog(db, u)
    if key not in items:
        raise HTTPException(404)
    return items[key], items


@router.get("/skills/{scope}/{key}")
def detail(scope: str, key: str, user=Depends(get_current_user)):
    with factory()() as db:
        return lookup(db, user["user_id"], scope + "/" + key)[0]


@router.put("/skills/{scope}/{key}/preferences")
def preferences(
    scope: str, key: str, payload: SkillPreferences, user=Depends(get_current_user)
):
    uid = user["user_id"]
    sid = scope + "/" + key
    with factory().begin() as db:
        item, items = lookup(db, uid, sid)
        if not capabilities()["enabled"] or (
            payload.enabled
            and any(
                child not in items or not allowed(items[child])
                for child in item["children"]
            )
        ):
            raise HTTPException(409, "技能或依赖未启用")
        if (
            payload.allow_auto
            and scope == "official"
            and item["invocation"] == "explicit"
        ):
            raise HTTPException(422, "仅允许手动调用")
        db.execute(
            text(
                """INSERT INTO skill_preferences(user_id,skill_id,enabled,allow_auto) VALUES(:u,:s,:enabled,:allow_auto)
        ON CONFLICT(user_id,skill_id) DO UPDATE SET enabled=:enabled,allow_auto=:allow_auto,updated_at=now(),revision=skill_preferences.revision+1"""
            ),
            dict(u=uid, s=sid, **payload.model_dump()),
        )
        if not payload.enabled:
            pause_dependent(db, uid, sid)
        return payload


def pause_dependent(db, user, key):
    db.execute(
        text(
            """UPDATE skill_runs SET status='paused',revision=revision+1,updated_at=now(),lease_until=NULL
    WHERE user_id=:u AND graph_json->'pins' ? :k AND status IN ('running','waiting_input','waiting_confirmation')"""
        ),
        dict(u=user, k=key),
    )


@router.get("/conversations/{cid}/skill-runs")
def runs(cid: str, user=Depends(get_current_user)):
    require_conversation(user["user_id"], cid)
    with factory()() as db:
        return dict(runs=list_runs(db, user["user_id"], cid))


@router.post("/conversations/{cid}/skill-runs/{rid}/actions")
async def action(
    cid: str, rid: UUID, payload: RunAction, user=Depends(get_current_user)
):
    if payload.action == "check_review":
        from backend.skill_runtime.review import refresh_review

        return await refresh_review(
            factory(), user["user_id"], cid, rid, payload.expected_revision
        )
    with factory().begin() as db:
        return control(db, user["user_id"], cid, rid, payload)


from fastapi import Header
from backend.schemas import DraftInput, PublishInput, RollbackInput
from backend.skill_runtime import creator
from backend.skill_runtime.mutations import mutate


@router.post("/skill-drafts")
def create_draft(body: DraftInput, user=Depends(get_current_user)):
    with factory().begin() as db:
        return creator.save_draft(db, user["user_id"], body)


@router.get("/skill-drafts/{did}")
def draft(did: UUID, user=Depends(get_current_user)):
    with factory().begin() as db:
        uid = user["user_id"]
        return creator.preview(db, uid, creator.draft(db, uid, did))


@router.put("/skill-drafts/{did}")
def edit_draft(did: UUID, body: DraftInput, user=Depends(get_current_user)):
    with factory().begin() as db:
        return creator.save_draft(db, user["user_id"], body, did)


@router.delete("/skill-drafts/{did}")
def discard(did: UUID, user=Depends(get_current_user)):
    with factory().begin() as db:
        if not db.execute(
            text("DELETE FROM skill_drafts WHERE id=:id AND user_id=:u"),
            dict(u=user["user_id"], id=did),
        ).rowcount:
            raise HTTPException(404)
        return {"cancelled": True}


@router.post("/skill-drafts/{did}/publish")
def publish(
    did: UUID,
    body: PublishInput,
    key: str = Header(alias="Idempotency-Key"),
    user=Depends(get_current_user),
):
    with factory().begin() as db:
        return creator.publish(db, user["user_id"], key, did, body)


@router.get("/skills/user/{sid}/versions")
def versions(sid: UUID, user=Depends(get_current_user)):
    with factory()() as db:
        return creator.versions(db, user["user_id"], sid)


@router.post("/skills/user/{sid}/rollback")
def rollback(
    sid: UUID,
    body: RollbackInput,
    key: str = Header(alias="Idempotency-Key"),
    user=Depends(get_current_user),
):
    with factory().begin() as db:
        return creator.publish(db, user["user_id"], key, sid, body, True)


@router.delete("/skills/user/{sid}")
def delete_skill(
    sid: UUID,
    expected_revision: int,
    key: str = Header(alias="Idempotency-Key"),
    user=Depends(get_current_user),
):
    uid = user["user_id"]
    with factory().begin() as db:

        def remove():
            item, _ = lookup(db, uid, f"user/{sid}")
            if int(item["version"]) != expected_revision:
                raise HTTPException(409)
            pause_dependent(db, uid, f"user/{sid}")
            db.execute(
                text("DELETE FROM user_skills WHERE id=:s AND user_id=:u"),
                dict(u=uid, s=sid),
            )
            db.execute(
                text("DELETE FROM skill_preferences WHERE user_id=:u AND skill_id=:k"),
                dict(u=uid, k=f"user/{sid}"),
            )
            return sid, expected_revision + 1

        return mutate(db, uid, key, "delete-skill", [sid, expected_revision], remove)
