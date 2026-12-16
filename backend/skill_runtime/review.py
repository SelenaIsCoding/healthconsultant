"""Refresh a professional review without taking approval data from the client."""

import httpx
from fastapi import HTTPException
from sqlalchemy import text

from backend.skills.mental_support import HttpProfessionalReviewer, approved_review
from .permissions import capabilities
from .repository import verify_permissions


async def refresh_review(sessions, user, cid, rid, revision):
    params = dict(u=user, c=cid, r=rid, v=revision)

    def pending(db):
        row = db.execute(
            text(
                """SELECT status,revision,graph_json,pending_json FROM skill_runs
            WHERE id=:r AND user_id=:u AND conversation_id=:c FOR UPDATE"""
            ),
            params,
        ).first()
        if not row:
            raise HTTPException(404)
        if (
            not capabilities()["enabled"]
            or row.status != "waiting_review"
            or row.revision != revision
        ):
            raise HTTPException(409, "任务状态已变更，请刷新")
        verify_permissions(db, params, row.graph_json, None)
        ticket = row.pending_json.get("review_id")
        if not ticket:
            raise HTTPException(409, "尚未取得审核单号，请稍后再试或退出任务")
        return ticket

    with sessions() as db:
        ticket = pending(db)
    try:
        result = await HttpProfessionalReviewer().review({"review_id": ticket})
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        raise HTTPException(409, "暂时无法核验审核结果，任务继续等待审核")
    if not approved_review(result) or result.get("review_id") != ticket:
        raise HTTPException(409, "尚未取得对应的专业审核通过记录")
    with sessions.begin() as db:
        if pending(db) != ticket:
            raise HTTPException(409, "审核任务已变更")
        db.execute(
            text(
                """UPDATE skill_runs SET status='waiting_input',revision=revision+1,
            updated_at=now(), pending_json='{}' WHERE id=:r"""
            ),
            params,
        )
        db.execute(
            text(
                """UPDATE skill_run_steps SET status='waiting_input'
            WHERE run_id=:r AND status='waiting_review'"""
            ),
            params,
        )
    return dict(skill_run_id=str(rid), revision=revision + 1, status="waiting_input")
