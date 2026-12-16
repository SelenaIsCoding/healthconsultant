from uuid import UUID
from fastapi import APIRouter, Depends, HTTPException, Header
from sqlalchemy import text
from backend.api.knowledge_routes import factory, get_current_user
from backend.health import plans, facts
from backend.schemas import FactInput, PlanInput
from backend.skill_runtime.permissions import capabilities
from backend.skill_runtime.repository import confirm_task
from backend.skill_runtime.mutations import mutate, digest

router = APIRouter(prefix="/api")


def register(kind, model, get, save):
    path = "/health-" + kind
    table = "health_" + kind

    def preview(db, u, body):
        confirm_task(db, u, kind, body)
        old = get(db, u, body.id) if body.id else None
        if body.expected_revision != (old["revision"] if old else 0):
            raise HTTPException(409, "记录已变更，请刷新")
        if not capabilities()["plans"]:
            if not old or body.skill_run_id:
                raise HTTPException(409, "长期保存未开启")
            if kind == "plans" and (
                (body.cloud and not old["cloud"])
                or body.status != old["status"]
                or len(body.items) != len(old["items"])
                or any(
                    item.status != previous["status"]
                    or item.depends_on != previous["depends_on"]
                    for item, previous in zip(body.items, old["items"])
                )
            ):
                raise HTTPException(409, "当前仅可纠正内容或撤销云端授权")
        new = body.model_dump(mode="json", exclude={"preview_digest"})
        refs = plans.source_refs(db, u, body.skill_run_id) if kind == "plans" else []
        return dict(
            before=old,
            after=new,
            source_count=len(refs),
            preview_digest=digest(u, kind, new, old, refs),
        )

    @router.get(path, name="list_" + kind)
    def listing(user=Depends(get_current_user)):
        u = user["user_id"]
        with factory()() as db:
            ids = db.scalars(
                text(
                    f"SELECT id FROM {table} WHERE user_id=:u ORDER BY updated_at DESC"
                ),
                dict(u=u),
            ).all()
            return [get(db, u, i) for i in ids]

    @router.post(path + "/preview", name="preview_" + kind)
    def inspect(body: model, user=Depends(get_current_user)):
        with factory()() as db:
            return preview(db, user["user_id"], body)

    @router.get(path + "/{oid}", name="read_" + kind)
    def read(oid: UUID, user=Depends(get_current_user)):
        with factory()() as db:
            return get(db, user["user_id"], oid)

    def confirm(body, key, user, oid=None):
        u = user["user_id"]
        if body.id != oid:
            raise HTTPException(409, "预览对象不匹配")
        with factory().begin() as db:

            def apply():
                if preview(db, u, body)["preview_digest"] != body.preview_digest:
                    raise HTTPException(409, "内容已修改，请重新预览")
                confirm_task(db, u, kind, body, apply=True)
                return save(db, u, body, key)

            return mutate(db, u, key, path, body.model_dump(mode="json"), apply)

    @router.post(path, name="save_" + kind)
    def create(
        body: model,
        key: str = Header(alias="Idempotency-Key"),
        user=Depends(get_current_user),
    ):
        return confirm(body, key, user)

    @router.patch(path + "/{oid}", name="update_" + kind)
    def update(
        oid: UUID,
        body: model,
        key: str = Header(alias="Idempotency-Key"),
        user=Depends(get_current_user),
    ):
        return confirm(body, key, user, oid)

    @router.delete(path + "/{oid}", name="delete_" + kind)
    def remove(
        oid: UUID,
        expected_revision: int,
        key: str = Header(alias="Idempotency-Key"),
        user=Depends(get_current_user),
    ):
        u = user["user_id"]
        with factory().begin() as db:

            def apply():
                if get(db, u, oid)["revision"] != expected_revision:
                    raise HTTPException(409, "请刷新")
                db.execute(
                    text(f"DELETE FROM {table} WHERE user_id=:u AND id=:id"),
                    dict(u=u, id=oid),
                )
                return oid, expected_revision + 1

            return mutate(db, u, key, path + "/delete", [oid, expected_revision], apply)


register("plans", PlanInput, plans.get_plan, plans.save)
register("facts", FactInput, facts.get_fact, facts.save)
