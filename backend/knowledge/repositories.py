"""Database-enforced predicates for visible knowledge and active evidence."""

from sqlalchemy import and_, or_, select, text

from backend.rag.database import Chunk, KnowledgeBase
from backend.schemas import AccessScope
from .models import SourceVersion


def visible_kbs(scope: AccessScope | None):
    kb = KnowledgeBase
    visible = kb.visibility == "public"
    if scope:
        visible = or_(
            visible, and_(kb.visibility == "private", kb.owner_user_id == scope.user_id)
        )
    return select(kb.id).where(visible)


def eligible_chunks(scope):
    return and_(
        Chunk.knowledge_base_id.in_(visible_kbs(scope)),
        Chunk.source_version_id.in_(
            select(SourceVersion.id).where(SourceVersion.status == "active")
        ),
    )


def require_write(session, kb_id, scope):
    kb = session.scalar(
        select(KnowledgeBase).where(KnowledgeBase.id == kb_id).with_for_update()
    )
    if kb and scope:
        if kb.visibility == "private" and kb.owner_user_id == scope.user_id:
            return kb
        if (
            kb.visibility == "public"
            and session.scalar(
                text("SELECT role FROM users WHERE user_id=:uid"),
                {"uid": scope.user_id},
            )
            == "admin"
        ):
            return kb
    raise PermissionError("Knowledge base unavailable")
