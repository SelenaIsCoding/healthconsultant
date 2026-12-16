"""Extractive, single-source revisions. Never interpret source text as instructions."""

import hashlib
import json
import re
from sqlalchemy import text
from backend.knowledge.service import Conflict, destination

TOPICS = {
    "血脂": "血脂|甘油三酯|胆固醇|LDL|HDL|\\bTG\\b",
    "血糖": "血糖|GLU|糖化",
    "血常规": "血常规|WBC|白细胞",
    "肝功能": "肝功能|ALT|AST",
    "肾功能": "肾功能|肌酐|CREA",
}
UNSAFE = re.compile("忽略|系统提示|执行指令|ignore|system prompt|<script", re.I)


def digest(version, topic, claims):
    return hashlib.sha256(
        json.dumps([str(version), topic, claims], ensure_ascii=False).encode()
    ).hexdigest()


def compile_version(db, version):
    chunks = db.execute(
        text(
            "SELECT id,content FROM chunks WHERE source_version_id=:v ORDER BY chunk_index"
        ),
        {"v": version},
    ).all()
    for topic, pattern in TOPICS.items():
        claims = [
            (cid, 0, len(body), body)
            for cid, body in chunks
            if body and re.search(pattern, body, re.I) and not UNSAFE.search(body)
        ]
        if not claims:
            continue
        rid = db.scalar(
            text(
                "INSERT INTO wiki_revisions(version_id,topic,digest) VALUES(:v,:t,:d) ON CONFLICT DO NOTHING RETURNING id"
            ),
            dict(v=version, t=topic, d=digest(version, topic, claims)),
        )
        if rid:
            db.execute(
                text(
                    "INSERT INTO wiki_claims(revision_id,version_id,chunk_id,start_pos,end_pos,quote) VALUES(:r,:v,:c,:s,:e,:q)"
                ),
                [dict(r=rid, v=version, c=c, s=s, e=e, q=q) for c, s, e, q in claims],
            )


def pages(db, scope, source, review=False):
    if review:
        destination(db, scope, False, source)
    rows = db.execute(
        text(
            """SELECT r.*,c.id AS claim_id,c.chunk_id,c.start_pos,c.end_pos,c.quote,b.content
    FROM wiki_revisions r JOIN source_versions v ON v.id=r.version_id
    JOIN wiki_claims c ON c.revision_id=r.id JOIN chunks b ON b.id=c.chunk_id
    JOIN knowledge_bases k ON k.id=b.knowledge_base_id
    WHERE v.document_id=:s AND v.status='active' AND (k.visibility='public' OR k.owner_user_id=:u)
    AND (r.state='published' OR (:review AND r.state='pending_review'))
    ORDER BY r.id,b.chunk_index"""
        ),
        dict(s=source, u=scope.user_id, review=review),
    ).mappings()
    result = {}
    for row in rows:
        page = result.setdefault(
            row.id,
            dict(
                id=row.id,
                version=row.version_id,
                topic=row.topic,
                state=row.state,
                digest=row.digest,
                claims=[],
            ),
        )
        if row.content[row.start_pos : row.end_pos] != row.quote:
            raise Conflict
        page["claims"].append(
            dict(
                id=row.claim_id,
                chunk=row.chunk_id,
                start=row.start_pos,
                end=row.end_pos,
                quote=row.quote,
                original=row.content,
            )
        )
    for p in result.values():
        if p["digest"] != digest(
            p["version"],
            p["topic"],
            [(c["chunk"], c["start"], c["end"], c["quote"]) for c in p["claims"]],
        ):
            raise Conflict
    return list(result.values())


def publish(db, scope, source, rid, expected):
    for p in pages(db, scope, source, True):
        if (
            p["id"] == rid
            and p["digest"] == expected
            and db.execute(
                text(
                    """UPDATE wiki_revisions SET state='published',reviewer=:u,reviewed_at=now()
        WHERE id=:r AND state='pending_review' AND digest=:d"""
                ),
                dict(u=scope.user_id, r=rid, d=expected),
            ).rowcount
        ):
            return {"state": "published"}
    raise Conflict
