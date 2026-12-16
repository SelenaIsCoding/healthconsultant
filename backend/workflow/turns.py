"""Compare-and-swap only after inference. No connection held across providers."""

import json, uuid, os
from fastapi import HTTPException
from sqlalchemy import text
from backend.db_utils.db_utils import now_iso


def start(db, u, c, key, digest):
    version = db.scalar(
        text(
            "SELECT generation FROM conversations WHERE user_id=:u AND conversation_id=:c"
        ),
        dict(u=u, c=c),
    )
    if version is None:
        raise HTTPException(404)
    previous = db.execute(
        text(
            "SELECT fingerprint,answer FROM chat_requests WHERE conversation_id=:c AND request_id=:k"
        ),
        dict(c=c, k=key),
    ).first()
    if previous and previous.fingerprint != digest:
        raise HTTPException(409, "重复请求内容不一致")
    return version, previous.answer if previous else None


def finish(db, u, c, key, digest, version, content, files, messages, metadata, state):
    now = now_iso()
    params = dict(u=u, c=c, v=version, n=now)
    if not db.execute(
        text(
            "UPDATE conversations SET generation=generation+1,updated_at=:n WHERE user_id=:u AND conversation_id=:c AND generation=:v"
        ),
        params,
    ).rowcount:
        raise HTTPException(409, "会话已变更，请刷新")
    for fid in sorted(files):
        if not db.scalar(
            text("SELECT file_id FROM files WHERE file_id=:f AND user_id=:u FOR SHARE"),
            dict(f=fid, u=u),
        ):
            raise HTTPException(409, "报告已删除")
    for fid, rev in files.items():
        if db.scalar(
            text("""SELECT count(*) FROM report_corrections WHERE file_id=:f"""),
            dict(f=fid),
        ) != rev or not db.scalar(
            text(
                "SELECT file_id FROM files WHERE file_id=:f AND user_id=:u AND status='ready' AND expires_at::timestamptz>now() FOR SHARE"
            ),
            dict(f=fid, u=u),
        ):
            raise HTTPException(409, "报告已变更")
    run = db.scalar(
        text(
            "INSERT INTO retrieval_runs(conversation_id,mode) VALUES(:c,:m) RETURNING id"
        ),
        dict(c=c, m=os.getenv("KNOWLEDGE_RETRIEVAL_MODE", "baseline")),
    )
    for src in metadata.get("sources", []):
        if src.get("source") != "knowledge_base":
            continue
        row = db.execute(
            text(
                """SELECT b.content FROM chunks b JOIN source_versions v ON v.id=b.source_version_id
        JOIN knowledge_bases k ON k.id=b.knowledge_base_id WHERE b.id=:b AND v.id=:v AND v.status='active'
        AND (k.visibility='public' OR k.owner_user_id=:u) FOR SHARE"""
            ),
            dict(b=src.get("chunk_id"), v=src.get("version_id"), u=u),
        ).first()
        if not row or not src.get("excerpt") or src["excerpt"] not in row.content:
            raise HTTPException(409, "来源已变更")
        if src.get("revision_id") and not db.scalar(
            text(
                """SELECT c.id FROM wiki_claims c JOIN wiki_revisions r ON r.id=c.revision_id WHERE r.state='published' AND r.id=:r AND c.id=:claim AND c.chunk_id=:b FOR SHARE"""
            ),
            dict(r=src["revision_id"], claim=src.get("claim_id"), b=src["chunk_id"]),
        ):
            raise HTTPException(409, "主题页已变更")
        db.execute(
            text(
                "INSERT INTO answer_citations VALUES(:r,:b,:v) ON CONFLICT DO NOTHING"
            ),
            dict(r=run, b=src["chunk_id"], v=src["version_id"]),
        )
    metadata["run_id"] = str(run)
    metadata["reset_context"] = state == {}
    for role, body, meta in [
        ("user", content, {"file_ids": list(files), "run_id": str(run)})
    ] + [("assistant", m, metadata) for m in messages]:
        db.execute(
            text(
                """INSERT INTO messages(message_id,conversation_id,user_id,role,content,metadata,created_at)
        VALUES(:id,:c,:u,:role,:body,:meta,:n)"""
            ),
            dict(
                params, id=uuid.uuid4().hex, role=role, body=body, meta=json.dumps(meta)
            ),
        )
    if state is not None:
        db.execute(
            text("DELETE FROM agent_session_state WHERE conversation_id=:c"), params
        )
        db.execute(
            text(
                """INSERT INTO agent_session_state(conversation_id,user_id,agent_history,scene_label,scene_attr,last_web_results,metadata,created_at,updated_at)
        VALUES(:c,:u,:history,:scene,:attr,:web,:meta,:n,:n)"""
            ),
            dict(
                params,
                history=json.dumps(state.get("agent_history", [])),
                scene=state.get("scene_label", ""),
                attr=json.dumps(state.get("scene_attribute", {})),
                web=json.dumps(state.get("search_results", {})),
                meta=json.dumps(state.get("compression", {})),
            ),
        )
    db.execute(
        text("INSERT INTO chat_requests VALUES(:c,:k,:d,:a)"),
        dict(c=c, k=key, d=digest, a="\n\n".join(messages)),
    )
