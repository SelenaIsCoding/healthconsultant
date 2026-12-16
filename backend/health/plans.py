import json
from sqlalchemy import text
from fastapi import HTTPException


def get_plan(db, user, oid):
    p = dict(u=user, id=oid)
    row = db.execute(
        text("SELECT * FROM health_plans WHERE user_id=:u AND id=:id FOR SHARE"), p
    ).first()
    if not row:
        raise HTTPException(404)
    items = []
    for item in db.execute(
        text("SELECT * FROM plan_items WHERE plan_id=:id ORDER BY position"), p
    ):
        items.append(
            dict(
                title=item.title,
                status=item.status,
                depends_on=item.depends_on,
                available=item.status == "pending"
                and row.status == "active"
                and all(items[j]["status"] == "completed" for j in item.depends_on),
            )
        )
    decisions = [
        dict(r._mapping)
        for r in db.execute(
            text(
                "SELECT decision,confirmed_at FROM plan_decisions WHERE plan_id=:id ORDER BY confirmed_at,change_index"
            ),
            p,
        )
    ]
    return dict(
        id=str(oid),
        goal=row.goal,
        status=row.status,
        revision=row.revision,
        items=items,
        cloud=row.cloud,
        needs_review=row.needs_review,
        questions=row.questions,
        decisions=decisions,
    )


def source_refs(db, user, run_id):
    if not run_id:
        return []
    refs = []
    params = dict(u=user, r=run_id)
    for row in db.execute(
        text(
            """SELECT DISTINCT file_id,file_revision,source_version_id
        FROM skill_dependencies d JOIN skill_runs r ON d.run_id=r.id
        WHERE r.user_id=:u AND r.id=:r ORDER BY file_id,source_version_id"""
        ),
        params,
    ):
        if row.file_id:
            if not db.scalar(
                text(
                    """SELECT f.file_id FROM files f JOIN users u ON u.user_id=f.user_id
                WHERE f.file_id=:f AND f.user_id=:u AND u.cloud_reports AND f.status='ready'
                AND f.expires_at::timestamptz>now()
                AND (SELECT count(*) FROM report_corrections WHERE file_id=:f)=:rev FOR SHARE"""
                ),
                dict(u=user, f=row.file_id, rev=row.file_revision),
            ):
                raise HTTPException(409, "报告已失效，请重新核对")
            refs.append(
                dict(file_id=row.file_id, revision=row.file_revision, report_owner=user)
            )
        else:
            if not db.scalar(
                text(
                    """SELECT v.id FROM source_versions v JOIN documents d ON d.id=v.document_id
                JOIN knowledge_bases k ON k.id=d.knowledge_base_id
                WHERE v.id=:id AND v.status='active' AND (k.visibility='public' OR k.owner_user_id=:u) FOR SHARE"""
                ),
                dict(id=row.source_version_id, u=user),
            ):
                raise HTTPException(409, "引用资料已失效")
            refs.append(dict(source_version_id=str(row.source_version_id)))
    return refs


def save(db, user, payload, key):
    p = dict(
        u=user,
        id=payload.id,
        goal=payload.goal,
        status=payload.status,
        q=json.dumps(payload.questions),
        cloud=payload.cloud,
    )
    if payload.id:
        row = db.execute(
            text(
                """UPDATE health_plans SET needs_review=false,revision=revision+1,updated_at=now(),goal=:goal,status=:status,questions=CAST(:q AS jsonb),cloud=:cloud WHERE user_id=:u AND id=:id RETURNING id,revision"""
            ),
            p,
        ).one()
        db.execute(text("DELETE FROM plan_items WHERE plan_id=:id"), p)
    else:
        row = db.execute(
            text(
                """INSERT INTO health_plans(user_id,goal,status,questions,cloud) VALUES(:u,:goal,:status,CAST(:q AS jsonb),:cloud) RETURNING id,revision"""
            ),
            p,
        ).one()
    for index, item in enumerate(payload.items):
        db.execute(
            text(
                """INSERT INTO plan_items(plan_id,title,status,depends_on,position) VALUES(:id,:title,:status,:depends_on,:i)"""
            ),
            dict(id=row.id, i=index, **item.model_dump()),
        )
    db.execute(
        text(
            "INSERT INTO plan_decisions(plan_id,decision,request_id,change_index,source_refs) VALUES(:id,CAST(:d AS jsonb),:k,0,CAST(:refs AS jsonb))"
        ),
        dict(
            id=row.id,
            k=key,
            refs=json.dumps(source_refs(db, user, payload.skill_run_id)),
            d=payload.model_dump_json(
                exclude={"preview_digest", "skill_run_id", "skill_revision"}
            ),
        ),
    )
    return row.id, row.revision
