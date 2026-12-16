import json
from uuid import uuid4
from fastapi import HTTPException
from sqlalchemy import text
from backend.schemas import PrivateDefinition
from .permissions import capabilities, catalog, allowed, authorized_tools
from .repository import confirm_task
from .templates import TEMPLATES
from .mutations import digest, mutate


def validate(db, user, sid, revision, data):
    if not capabilities()["creator"]:
        raise HTTPException(409, "创建器未启用")
    definition = PrivateDefinition.model_validate(data)
    entries = catalog(db, user)
    old = entries.get(f"user/{sid}")
    if sid and not old:
        raise HTTPException(404)
    if revision != (int(old["version"]) if old else 0):
        raise HTTPException(409, "基础版本已变更")
    if old and old["name"] != definition.slug:
        raise HTTPException(422, "不能更改技能标识")
    for item in entries.values():
        if item != old and (
            item["name"] == definition.slug
            or item["display_name"] == definition.display_name
        ):
            raise HTTPException(422, "技能名称不可用")
    if definition.children and not capabilities()["composition"]:
        raise HTTPException(422, "组合未开启，无法委托子技能")
    for child in definition.children:
        if child not in entries:
            raise HTTPException(404)
        if (
            not child.startswith("official/")
            or not allowed(entries[child])
            or entries[child]["invocation"] == "explicit"
        ):
            raise HTTPException(422, "只能委托已启用的官方业务技能")
    permitted = authorized_tools(entries)
    if not set(definition.tools) <= permitted:
        raise HTTPException(422, "未获工具权限")
    return old["definition"] if old else {}


def draft(db, user, did):
    row = db.execute(
        text(
            "SELECT * FROM skill_drafts WHERE user_id=:u AND id=:id AND expires_at>now() FOR UPDATE"
        ),
        dict(u=user, id=did),
    ).first()
    if not row:
        raise HTTPException(404)
    return row


def preview(db, user, row):
    d = row.definition_json
    old = validate(db, user, row.skill_id, row.base_revision, d)
    permissions = {k: d[k] for k in ("tools", "children")}
    template = TEMPLATES.get(d.get("template"), "无")
    return dict(
        id=str(row.id),
        revision=row.revision,
        expected_revision=row.base_revision,
        definition=d,
        permissions=permissions,
        changes={
            k: dict(before=old.get(k), after=v) for k, v in d.items() if v != old.get(k)
        },
        markdown="---\n"
        + json.dumps(
            dict(name=d["slug"], description=d["description"], **permissions),
            ensure_ascii=False,
            indent=2,
        )
        + "\n---\n"
        + f"输入：{d['input']}\n步骤：{' → '.join(d['actions'])}\n模板：{template}\n输出：{d['output']}\n停止：{d['stop']}",
        preview_digest=digest(
            user, row.id, row.revision, row.skill_id, row.base_revision, d
        ),
    )


def save_draft(db, user, body, did=None):
    db.execute(
        text("DELETE FROM skill_drafts WHERE user_id=:u AND expires_at<=now()"),
        dict(u=user),
    )
    d = body.model_dump(exclude={"skill_id", "expected_revision"})
    validate(db, user, body.skill_id, body.expected_revision, d)
    params = dict(u=user, s=body.skill_id, v=body.expected_revision, d=json.dumps(d))
    if did:
        row = draft(db, user, did)
        if row.skill_id != body.skill_id or row.base_revision != body.expected_revision:
            raise HTTPException(409)
        db.execute(
            text(
                "UPDATE skill_drafts SET definition_json=CAST(:d AS jsonb),revision=revision+1,updated_at=now() WHERE id=:id"
            ),
            dict(params, id=did),
        )
    else:
        did = db.scalar(
            text(
                "INSERT INTO skill_drafts(user_id,skill_id,base_revision,definition_json) VALUES(:u,:s,:v,CAST(:d AS jsonb)) RETURNING id"
            ),
            params,
        )
    return preview(db, user, draft(db, user, did))


def versions(db, user, sid):
    rows = db.execute(
        text(
            """SELECT v.version,v.definition_json,s.revision,v.created_at FROM user_skills s JOIN user_skill_versions v ON s.id=v.skill_id
    WHERE s.id=:s AND s.user_id=:u ORDER BY v.version DESC"""
        ),
        dict(s=sid, u=user),
    ).all()
    if not rows:
        raise HTTPException(404)
    return [
        dict(
            version=r.version,
            definition=r.definition_json,
            expected_revision=r.revision,
            created_at=r.created_at,
            preview_digest=digest(user, sid, r.revision, r.version, r.definition_json),
        )
        for r in rows
    ]


def publish(db, user, key, oid, body, rollback=False):
    def apply():
        if rollback:
            item = next(
                (r for r in versions(db, user, oid) if r["version"] == body.version),
                None,
            )
            if not item:
                raise HTTPException(404)
            sid = oid
        else:
            row = draft(db, user, oid)
            item = preview(db, user, row)
            sid = row.skill_id
        if (
            body.preview_digest != item["preview_digest"]
            or body.expected_revision != item["expected_revision"]
        ):
            raise HTTPException(409, "请重新预览")
        data = item["definition"]
        validate(db, user, sid, body.expected_revision, data)
        confirm_task(db, user, "creator", body, apply=True)
        v = body.expected_revision + 1
        p = dict(
            s=sid or uuid4(),
            u=user,
            v=v,
            d=json.dumps(data),
            hash=digest(data),
            slug=data["slug"],
        )
        if sid:
            db.execute(
                text(
                    "UPDATE user_skills SET active_version=:v,revision=:v,updated_at=now() WHERE id=:s AND user_id=:u"
                ),
                p,
            )
        else:
            db.execute(
                text(
                    "INSERT INTO user_skills(id,user_id,slug,active_version) VALUES(:s,:u,:slug,1)"
                ),
                p,
            )
        db.execute(
            text(
                "INSERT INTO user_skill_versions(skill_id,version,definition_json,digest) VALUES(:s,:v,CAST(:d AS jsonb),:hash)"
            ),
            p,
        )
        if not rollback:
            db.execute(
                text("DELETE FROM skill_drafts WHERE id=:id AND user_id=:u"),
                dict(id=oid, u=user),
            )
        return p["s"], v

    return mutate(db, user, key, ["publish", oid, rollback], body.model_dump(), apply)
