"""Turn leases are short transactions. Inference holds no database connection."""

import json
from sqlalchemy import text
from fastapi import HTTPException
from .permissions import (
    capabilities,
    catalog,
    require_selection,
    allowed,
    authorized_tools,
)

ACTIVE = "('running','waiting_input','waiting_confirmation','waiting_review')"
CONFLICT = "任务已变更或已过期，请刷新"
LEASE = "now()+interval '5 minutes'"


def list_runs(db, user, cid):
    rows = db.execute(
        text(
            f"""SELECT id,status,revision,graph_json,pending_json,lease_until<=now() expired FROM skill_runs
    WHERE user_id=:u AND conversation_id=:c AND (status IN {ACTIVE} OR status='paused') ORDER BY updated_at DESC"""
        ),
        dict(u=user, c=cid),
    )
    return [
        dict(
            skill_run_id=str(r.id),
            status=r.status,
            revision=r.revision,
            selected_skills=r.graph_json.get("roots", []),
            question=r.pending_json.get("question"),
            file_ids=list(r.graph_json.get("files", {})),
            plan_id=r.graph_json.get("plan_id"),
            confirmations=r.pending_json.get("confirmations", []),
            plan_draft=(
                r.pending_json.get("plan_draft")
                if r.status == "waiting_confirmation" and capabilities()["plans"]
                else None
            ),
            expired=bool(r.expired),
        )
        for r in rows
    ]


def control(db, user, cid, rid, payload):
    params = dict(u=user, c=cid, r=rid, v=payload.expected_revision)
    db.execute(
        text(
            "SELECT conversation_id FROM conversations WHERE user_id=:u AND conversation_id=:c FOR UPDATE"
        ),
        params,
    )
    row = db.execute(
        text(
            "SELECT *,lease_until<=now() expired FROM skill_runs WHERE user_id=:u AND conversation_id=:c AND id=:r FOR UPDATE"
        ),
        params,
    ).first()
    if not row:
        raise HTTPException(404)
    action = payload.action
    if row.revision != payload.expected_revision or row.status not in {
        "paused",
        "running",
        "waiting_input",
        "waiting_confirmation",
        "waiting_review",
    }:
        raise HTTPException(409, CONFLICT)
    if action == "resume":
        expired = row.status == "running" and row.expired
        if not capabilities()["enabled"] or not (expired or row.status == "paused"):
            raise HTTPException(409, CONFLICT)
        if any(
            r["status"] != "paused" and r["skill_run_id"] != str(rid)
            for r in list_runs(db, user, cid)
        ):
            raise HTTPException(409, CONFLICT)
        verify_permissions(db, params, row.graph_json, None)
        if expired:
            db.execute(
                text(
                    """UPDATE skill_requests SET status='cancelled',lease_until=NULL
                WHERE run_id=:r AND status='running'"""
                ),
                params,
            )
    if action == "pause" and row.status in {"paused", "waiting_review"}:
        raise HTTPException(409, CONFLICT)
    resume_status = (
        "waiting_confirmation"
        if row.pending_json.get("confirmations")
        else "waiting_input"
    )
    status = dict(cancel="cancelled", pause="paused", resume=resume_status)[action]
    db.execute(
        text(
            """UPDATE skill_runs SET status=:s,revision=revision+1,lease_until=NULL,updated_at=now(),
    pending_json=CASE WHEN :s='cancelled' THEN '{}'::jsonb ELSE pending_json END WHERE id=:r"""
        ),
        dict(params, s=status),
    )
    if action == "resume":
        db.execute(
            text(
                """UPDATE skill_run_steps SET status=:s
                WHERE run_id=:r AND status IN ('paused','running')"""
            ),
            dict(params, s=status),
        )
    return dict(skill_run_id=str(rid), revision=row.revision + 1, status=status)


def verify(db, user, graph):
    pins = graph.get("pins", {})
    entries = catalog(db, user, {k: v["version"] for k, v in pins.items()})
    require_selection(entries, graph.get("roots", []))
    if len(pins) > 1 and not capabilities()["composition"]:
        raise HTTPException(409, "组合技能已停用")
    for key, pin in pins.items():
        if (
            key.startswith("user/")
            and key in entries
            and not set(entries[key]["tools"]) <= authorized_tools(entries)
        ):
            raise HTTPException(409, "工具权限已撤回")
        if (
            key not in entries
            or not allowed(entries[key])
            or entries[key]["version"] != pin["version"]
            or entries[key]["digest"] != pin["digest"]
        ):
            raise HTTPException(409, "技能版本或权限已变更，请重新开始")
    return entries


def loaded_edges(db, rid):
    """Read only previously committed edges for an already owner-checked run."""
    rows = db.execute(
        text(
            "SELECT skill_id, depends_on FROM skill_run_steps WHERE run_id=:r ORDER BY skill_id"
        ),
        dict(r=rid),
    )
    return [(parent, child) for child, parents in rows for parent in parents]


def reserve(db, user, cid, key, digest, payload):
    p = dict(u=user, c=cid, k=key, d=digest)
    if not db.scalar(
        text(
            "SELECT conversation_id FROM conversations WHERE user_id=:u AND conversation_id=:c FOR UPDATE"
        ),
        p,
    ):
        raise HTTPException(404)
    req = db.execute(
        text(
            "SELECT *,lease_until>now() live FROM skill_requests WHERE conversation_id=:c AND request_id=:k"
        ),
        p,
    ).first()
    if req:
        if req.fingerprint != digest or req.status != "running":
            raise HTTPException(409, CONFLICT)
        if req.live:
            return dict(in_progress=True, skill_run_id=str(req.run_id))
    rid = payload.skill_run_id or (req.run_id if req else None)
    graph = {"roots": payload.requested_skills}
    pending = {}
    candidate = None
    if rid:
        row = db.execute(
            text(
                """SELECT * FROM skill_runs WHERE user_id=:u AND conversation_id=:c AND id=:r FOR UPDATE"""
            ),
            dict(p, r=rid),
        ).first()
        if not row:
            raise HTTPException(404)
        if req and (row.status != "running" or row.last_request_id != key):
            raise HTTPException(409, CONFLICT)
        if not req and (
            row.status not in ("waiting_input", "waiting_confirmation")
            or row.revision != payload.expected_revision
        ):
            raise HTTPException(409, CONFLICT)
        graph = row.graph_json
        pending = row.pending_json
        if not set(graph.get("files", {})).issubset(payload.file_ids):
            raise HTTPException(409, "请重新选择本任务依赖的已确认报告")
        if graph.get("plan_id") and str(payload.plan_id) != graph["plan_id"]:
            raise HTTPException(409, "请重新选择原计划")
    elif db.scalar(
        text(
            "SELECT id FROM skill_runs WHERE conversation_id=:c AND status IN ('running','waiting_review')"
        ),
        p,
    ):
        raise HTTPException(409, "当前任务执行中或等待专业审核，请稍后重试或退出任务")
    else:
        if not payload.requested_skills and not payload.plan_id:
            candidate = db.execute(
                text(
                    """SELECT id,revision+1 AS revision FROM skill_runs
            WHERE conversation_id=:c AND user_id=:u AND status='waiting_input'
            AND NOT (graph_json ? 'plan_id') FOR UPDATE"""
                ),
                p,
            ).first()
        db.execute(
            text(
                "UPDATE skill_runs SET status='paused',revision=revision+1,updated_at=now() WHERE conversation_id=:c AND status IN ('waiting_input','waiting_confirmation')"
            ),
            p,
        )
    if payload.plan_id:
        from backend.health.plans import get_plan

        selected = get_plan(db, user, payload.plan_id)
        if (
            not capabilities()["plans"]
            or not selected["cloud"]
            or selected["status"] != "active"
        ):
            raise HTTPException(409, "请先启用计划并授权云端处理")
        if any(
            version is not None and version != selected["revision"]
            for version in (graph.get("plan_revision"), payload.plan_revision)
        ):
            raise HTTPException(409, CONFLICT)
        graph.update(plan_id=str(payload.plan_id), plan_revision=selected["revision"])
        graph["roots"] = graph["roots"] or ["official/follow-up"]
        pending["plan"] = {k: selected[k] for k in ("goal", "items", "questions")}
    entries = verify(db, user, graph)
    graph["pins"] = {
        **{
            k: {f: entries[k][f] for f in ("version", "digest")} for k in graph["roots"]
        },
        **graph.get("pins", {}),
    }
    p.update(g=json.dumps(graph))
    if not rid:
        rid = db.scalar(
            text(
                "INSERT INTO skill_runs(user_id,conversation_id,status) VALUES(:u,:c,'running') RETURNING id"
            ),
            p,
        )
    p.update(r=rid)
    v = db.scalar(
        text(
            f"""UPDATE skill_runs SET status='running',revision=revision+1,graph_json=CAST(:g AS jsonb),last_request_id=:k,lease_until={LEASE},updated_at=now() WHERE id=:r RETURNING revision"""
        ),
        p,
    )
    db.execute(
        text(
            f"""INSERT INTO skill_requests(conversation_id,request_id,run_id,fingerprint,status,lease_until)
    VALUES(:c,:k,:r,:d,'running',{LEASE}) ON CONFLICT(conversation_id,request_id) DO UPDATE SET lease_until=excluded.lease_until"""
        ),
        p,
    )
    return dict(
        **p,
        v=v,
        candidate=candidate,
        graph=graph,
        context=dict(
            skill_catalog=entries,
            requested_skills=graph["roots"],
            skill_run=dict(
                resume=bool(payload.skill_run_id),
                edges=loaded_edges(db, rid),
                composition=capabilities()["composition"],
                plan=pending.get("plan"),
                pending=pending.get("question"),
                asked_fields=pending.get("asked_fields", []),
            ),
        ),
    )


def commit_run(db, lease, result, files):
    p = dict(lease)
    graph = p["graph"]
    status = result.get("skill_status", "failed")
    roots = result.get("selected_skills", graph["roots"])
    steps = result.get("steps", [])
    if not steps:
        edges = loaded_edges(db, p["r"])
        steps = [
            dict(skill_id=k, parents=[a for a, b in edges if b == k], **pin)
            for k, pin in graph["pins"].items()
        ]
    graph.update(
        roots=roots,
        selection_source=result.get("selection_source"),
        files=files,
        pins={s["skill_id"]: {k: s[k] for k in ("version", "digest")} for s in steps},
    )
    if not capabilities()["enabled"] or not db.scalar(
        text(
            """SELECT id FROM skill_runs WHERE id=:r AND user_id=:u AND conversation_id=:c AND revision=:v
    AND status='running' AND lease_until>now() AND last_request_id=:k FOR UPDATE"""
        ),
        p,
    ):
        raise HTTPException(409, CONFLICT)
    verify_permissions(db, p, graph, result.get("selection_source"))
    pending = {}
    if status == "waiting_review" and result.get("review_id"):
        pending["review_id"] = result["review_id"]
    if status == "waiting_confirmation":
        pending["confirmations"] = [
            kind
            for kind, targets in CONFIRMATIONS.items()
            if targets.intersection(roots)
        ]
        if (
            "plans" in pending["confirmations"]
            and result.get("plan_draft")
            and not graph.get("plan_id")
            and capabilities()["plans"]
        ):
            from backend.schemas import PlanDraft

            pending["plan_draft"] = PlanDraft.model_validate(
                result["plan_draft"]
            ).model_dump()
    if status == "waiting_input" and result.get("messages"):
        pending["question"] = result["messages"][0][:240]
        pending["asked_fields"] = result.get("asked_fields", [])
    p.update(s=status, g=json.dumps(graph), pending=json.dumps(pending))
    db.execute(
        text(
            """UPDATE skill_runs SET status=:s,revision=revision+1,graph_json=CAST(:g AS jsonb),pending_json=CAST(:pending AS jsonb),lease_until=NULL,updated_at=now() WHERE id=:r"""
        ),
        p,
    )
    db.execute(text("DELETE FROM skill_run_steps WHERE run_id=:r"), p)
    awaiting = {
        key
        for kind in pending.get("confirmations", [])
        for key in CONFIRMATIONS[kind]
        if key in roots
    }
    for step in steps:
        q = dict(p, **step)
        if status == "waiting_confirmation" and step["skill_id"] not in awaiting:
            q["s"] = "completed"
        q["refs"] = json.dumps(step.get("result_refs", []))
        db.execute(
            text(
                """INSERT INTO skill_run_steps(run_id,step_id,skill_id,version,digest,depends_on,status,result_refs)
        VALUES(:r,:skill_id,:skill_id,:version,:digest,:parents,:s,CAST(:refs AS jsonb))"""
            ),
            q,
        )
        for fid, revision in files.items():
            db.execute(
                text(
                    "INSERT INTO skill_dependencies(run_id,step_id,file_id,file_revision) VALUES(:r,:skill_id,:f,:rev)"
                ),
                dict(q, f=fid, rev=revision),
            )
        for version in {
            s.get("version_id")
            for s in result.get("sources", [])
            if s.get("version_id")
        }:
            db.execute(
                text(
                    "INSERT INTO skill_dependencies(run_id,step_id,source_version_id) VALUES(:r,:skill_id,:version)"
                ),
                dict(q, version=version),
            )
    return dict(
        skill_run_id=str(p["r"]),
        skill_status=status,
        skill_revision=p["v"] + 1,
        selected_skills=roots,
        selection_source=result.get("selection_source"),
    )


def record_response(db, lease, run_id):
    db.execute(
        text(
            """UPDATE skill_requests SET status='completed',lease_until=NULL,
    authorization_json=(SELECT graph_json FROM skill_runs WHERE id=:r AND user_id=:u),
    response_message_ids=ARRAY(
    SELECT message_id FROM messages WHERE conversation_id=:c AND role='assistant' AND metadata::jsonb->>'run_id'=:id ORDER BY id)
    WHERE conversation_id=:c AND request_id=:k"""
        ),
        dict(lease, id=run_id),
    )


def resume_reply(sessions, lease):
    """Move the provisional request onto the paused run only after intent routing."""
    candidate = lease["candidate"]
    p = dict(lease, old=candidate.id, old_rev=candidate.revision)
    with sessions.begin() as db:
        db.execute(
            text(
                "SELECT 1 FROM conversations WHERE conversation_id=:c AND user_id=:u FOR UPDATE"
            ),
            p,
        )
        row = db.execute(
            text(
                """SELECT graph_json,pending_json FROM skill_runs WHERE id=:old AND user_id=:u
        AND conversation_id=:c AND revision=:old_rev AND status='paused' FOR UPDATE"""
            ),
            p,
        ).first()
        if not row:
            raise HTTPException(409, CONFLICT)
        graph = row.graph_json
        if any(
            lease["files"].get(fid) != rev
            for fid, rev in graph.get("files", {}).items()
        ):
            raise HTTPException(409, "请重新选择原报告后继续")
        entries = verify(db, p["u"], graph)
        db.execute(
            text(
                """UPDATE skill_requests SET run_id=:old WHERE conversation_id=:c AND request_id=:k AND run_id=:r"""
            ),
            p,
        )
        if not db.execute(
            text(
                """UPDATE skill_runs SET status='cancelled' WHERE id=:r AND user_id=:u AND conversation_id=:c
        AND status='running' AND revision=:v AND lease_until>now() AND last_request_id=:k"""
            ),
            p,
        ).rowcount:
            raise HTTPException(409, CONFLICT)
        db.execute(
            text(
                """UPDATE skill_runs SET status='running',revision=revision+1,updated_at=now(),last_request_id=:k,
        lease_until=(SELECT lease_until FROM skill_runs WHERE id=:r) WHERE id=:old"""
            ),
            p,
        )
        edges = loaded_edges(db, candidate.id)
        db.execute(text("DELETE FROM skill_runs WHERE id=:r"), p)
    lease.update(r=candidate.id, v=candidate.revision + 1, candidate=None, graph=graph)
    return dict(
        requested_skills=graph["roots"],
        skill_catalog=entries,
        skill_run=dict(
            resume=True,
            edges=edges,
            composition=capabilities()["composition"],
            pending=row.pending_json.get("question"),
            asked_fields=row.pending_json.get("asked_fields", []),
        ),
    )


def release_provisional(sessions, lease):
    """A failed natural continuation must not occupy the foreground lease."""
    candidate = lease["candidate"]
    with sessions.begin() as db:
        db.execute(
            text(
                "SELECT 1 FROM conversations WHERE user_id=:u AND conversation_id=:c FOR UPDATE"
            ),
            lease,
        )
        released = db.execute(
            text(
                """UPDATE skill_runs SET status='cancelled',revision=revision+1,
                lease_until=NULL,updated_at=now()
                WHERE user_id=:u AND conversation_id=:c AND id=:r AND status='running'
                AND revision=:v AND last_request_id=:k"""
            ),
            lease,
        )
        if released.rowcount:
            db.execute(
                text(
                    """UPDATE skill_runs SET status='waiting_input',revision=revision+1,updated_at=now()
                    WHERE user_id=:u AND conversation_id=:c AND id=:old
                    AND status='paused' AND revision=:expected"""
                ),
                dict(lease, old=candidate.id, expected=candidate.revision),
            )


def check_lease(sessions, lease, state):
    """Check the current lease and authorizations before leaving a step boundary."""
    updates = {}
    route = state.get("route_result")
    if (
        lease.get("candidate")
        and route
        and route.input_type == "clarification_response"
        and "selection_source" not in state
    ):
        try:
            updates = resume_reply(sessions, lease)
        except HTTPException:
            release_provisional(sessions, lease)
            raise
    graph = lease["graph"]
    steps = state.get("skill_plan", [])
    if steps:
        graph = {
            **graph,
            "roots": state["selected_skills"],
            "pins": {
                step["skill_id"]: {key: step[key] for key in ("version", "digest")}
                for step in steps
            },
        }
    with sessions() as db:
        if not capabilities()["enabled"] or not db.scalar(
            text(
                """SELECT id FROM skill_runs WHERE user_id=:u AND conversation_id=:c
            AND id=:r AND status='running' AND revision=:v AND last_request_id=:k
            AND lease_until>now()"""
            ),
            lease,
        ):
            raise HTTPException(409, CONFLICT)
        if state.get("attachments") and not db.scalar(
            text("SELECT cloud_reports FROM users WHERE user_id=:u"), lease
        ):
            raise HTTPException(409, "云端授权已变更")
        for fid, revision in lease.get("files", {}).items():
            if not db.scalar(
                text(
                    """SELECT file_id FROM files WHERE file_id=:f AND user_id=:u AND status='ready' AND expires_at::timestamptz>now()
                AND (SELECT count(*) FROM report_corrections WHERE file_id=:f)=:rev"""
                ),
                dict(u=lease["u"], f=fid, rev=revision),
            ):
                raise HTTPException(409, "报告已变更")
        verify_permissions(db, lease, graph, state.get("selection_source"))
    return updates


def verify_permissions(db, p, graph, source):
    current = verify(db, p["u"], graph)
    if source == "auto" and any(not current[k]["allow_auto"] for k in graph["roots"]):
        raise HTTPException(409, CONFLICT)
    if graph.get("plan_id") and (
        not capabilities()["plans"]
        or not db.scalar(
            text(
                "SELECT id FROM health_plans WHERE user_id=:u AND id=:plan_id AND revision=:plan_revision AND cloud FOR SHARE"
            ),
            dict(p, **graph),
        )
    ):
        raise HTTPException(409, CONFLICT)


CONFIRMATIONS = {
    "facts": {"official/health-profile"},
    "plans": {
        "official/health-planning",
        "official/lifestyle-coaching",
        "official/follow-up",
    },
    "creator": {"official/skill-creator"},
}


def confirm_task(db, user, kind, body, *, apply=False):
    if body.skill_run_id is None:
        return
    params = dict(u=user, r=body.skill_run_id, v=body.skill_revision)
    row = db.execute(
        text(
            """SELECT graph_json,pending_json,status,revision FROM skill_runs
        WHERE id=:r AND user_id=:u FOR UPDATE"""
        ),
        params,
    ).first()
    if not row:
        raise HTTPException(404)
    pending = row.pending_json.get("confirmations", [])
    if (
        row.status != "waiting_confirmation"
        or row.revision != body.skill_revision
        or kind not in pending
    ):
        raise HTTPException(409, CONFLICT)
    if (
        kind == "plans"
        and row.graph_json.get("plan_id")
        and row.graph_json["plan_id"] != str(body.id)
    ):
        raise HTTPException(409, "请打开任务关联的计划")
    verify_permissions(db, params, row.graph_json, None)
    if not apply:
        return
    remaining = [k for k in pending if k != kind]
    next_pending = {"confirmations": remaining} if remaining else {}
    if "plans" in remaining and row.pending_json.get("plan_draft"):
        next_pending["plan_draft"] = row.pending_json["plan_draft"]
    params.update(
        status="waiting_confirmation" if remaining else "completed",
        pending=json.dumps(next_pending),
    )
    db.execute(
        text(
            """UPDATE skill_runs SET status=:status,revision=revision+1,updated_at=now(),pending_json=CAST(:pending AS jsonb)
        WHERE id=:r AND revision=:v AND user_id=:u"""
        ),
        params,
    )
    db.execute(
        text(
            """UPDATE skill_run_steps SET status='completed' WHERE run_id=:r
        AND (skill_id=ANY(:targets) OR :status='completed')"""
        ),
        dict(params, targets=list(CONFIRMATIONS[kind])),
    )


def replay_ids(db, user, cid, key, files):
    request = db.execute(
        text(
            """SELECT q.authorization_json,q.response_message_ids,r.graph_json,
            (SELECT m.metadata::jsonb->>'selection_source' FROM messages m
             WHERE m.conversation_id=q.conversation_id AND m.user_id=:u
             AND m.message_id=q.response_message_ids[1]) AS original_source
        FROM skill_requests q JOIN skill_runs r ON q.run_id=r.id
        WHERE r.user_id=:u AND q.conversation_id=:c AND q.request_id=:k
        AND q.status='completed' FOR SHARE"""
        ),
        dict(u=user, c=cid, k=key),
    ).first()
    if not request:
        return []
    snapshot = request.authorization_json or request.graph_json
    if snapshot.get("files", {}) != files:
        raise HTTPException(409, "报告版本已变更")
    for fid in files:
        if not db.scalar(
            text(
                """SELECT file_id FROM files WHERE user_id=:u AND file_id=:f
        AND status='ready' AND expires_at::timestamptz>now() FOR SHARE"""
            ),
            dict(u=user, f=fid),
        ):
            raise HTTPException(409, "报告已失效")
    source = snapshot.get("selection_source") or request.original_source
    verify_permissions(db, dict(u=user), snapshot, source)
    return request.response_message_ids
