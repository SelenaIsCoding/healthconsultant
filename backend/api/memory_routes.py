"""Authenticated handlers for versioned long-term memory."""

from typing import Literal
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import AwareDatetime, ConfigDict, Field, StrictBool, model_validator

from backend.schemas import MemoryPayload, StrictPayload


class MemoryCreate(MemoryPayload):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    content: str = Field(min_length=1, max_length=2048)
    request_id: str = Field(
        default_factory=lambda: uuid4().hex, min_length=1, max_length=128
    )
    expected_generation: int = Field(0, ge=0)
    source_type: Literal["manual", "file", "conversation"] = "manual"
    source_id: str | None = Field(None, min_length=1, max_length=128)
    kind: Literal["semantic", "episodic"] = "semantic"
    predicate: str | None = Field(None, min_length=1, max_length=128)
    confirmed: StrictBool = False
    cloud: StrictBool = False
    observed_at: AwareDatetime | None = None
    valid_from: AwareDatetime | None = None
    valid_to: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_create(self):
        if self.cloud and not self.confirmed:
            raise ValueError("云端处理需要确认")
        if self.valid_from and self.valid_to and self.valid_from >= self.valid_to:
            raise ValueError("无效时间范围")
        return self


class Revision(StrictPayload):
    request_id: str = Field(min_length=1, max_length=128)
    expected_generation: int = Field(ge=1)
    version_id: str = Field(min_length=1, max_length=128)


class Correction(Revision):
    value: str = Field(min_length=1, max_length=2048)
    confirmed: Literal[True]
    unit: str | None = Field(None, max_length=32)
    observed_at: AwareDatetime | None = None
    valid_from: AwareDatetime | None = None


def public(row):
    allowed = "fact_id version_id subject predicate kind value unit observed_at valid_from valid_to recorded_at generation source_type source_id source_version status action category tags importance superseded_at".split()
    result = {k: row[k] for k in allowed if k in row}
    result.update(memory_id=row["fact_id"], content=row.get("value"))
    if row.get("status") == "pending":
        result["pending_reason"] = "requires_confirmation"
    return result


def change(owner, action, **params):
    from backend.long_memory.store import MemoryStore, MemoryConflict, MemoryNotFound

    try:
        outcome = MemoryStore().mutate(owner, action=action, **params)
    except MemoryNotFound:
        raise HTTPException(404, "记忆不存在") from None
    except MemoryConflict:
        raise HTTPException(409, "记忆已变更或请求冲突") from None
    except ValueError:
        raise HTTPException(422, "无效的记忆操作") from None
    return {"memory": public(outcome)}


def versions(owner, fact_id):
    from backend.long_memory.store import MemoryStore

    rows = MemoryStore().versions(owner, fact_id)
    if not rows:
        raise HTTPException(404, "记忆不存在")
    return rows


def memory_router(current_user):
    router = APIRouter(prefix="/api/memories")
    auth = Depends(current_user)

    @router.get("")
    def memories(at: AwareDatetime | None = None, user=auth):
        from backend.long_memory.store import MemoryStore
        from backend.storage.memory import legacy_items

        owner = user["user_id"]
        rows = MemoryStore().read(
            owner, at=at, history=True, include_pending=at is None
        )
        items = [public(row) for row in rows]
        if at is None:
            items.extend(legacy_items(owner))
        return {"memories": items}

    @router.get("/{fact_id}")
    def detail(fact_id: str, user=auth):
        return {"versions": [public(row) for row in versions(user["user_id"], fact_id)]}

    @router.post("")
    def create(payload: MemoryCreate, user=auth):
        from backend.skill_runtime.permissions import capabilities
        from backend.storage.memory import save_legacy
        from backend.long_memory.context import strategy

        owner = user["user_id"]
        if capabilities()["enabled"]:
            raise HTTPException(409, "请通过个人档案预览并确认后保存")
        if (
            strategy() == "LEGACY"
            and payload.model_fields_set <= MemoryPayload.model_fields.keys()
        ):
            return {
                "memory": save_legacy(
                    owner, payload.model_dump(include=set(MemoryPayload.model_fields))
                )
            }

        data = payload.model_dump(exclude={"content", "predicate"})
        result = change(
            owner,
            "ADD",
            predicate=payload.predicate or payload.request_id,
            value=payload.content,
            **data
        )
        result["memory"].update(
            content=payload.content,
            category=payload.category,
            tags=payload.tags,
            importance=payload.importance,
        )
        return result

    @router.post("/{fact_id}/confirm")
    def confirm(fact_id: str, payload: Revision, user=auth):
        return change(
            user["user_id"], "CONFIRM", fact_id=fact_id, **payload.model_dump()
        )

    @router.post("/{fact_id}/revoke")
    def revoke(fact_id: str, payload: Revision, user=auth):
        return change(
            user["user_id"], "REVOKE", fact_id=fact_id, **payload.model_dump()
        )

    @router.post("/{fact_id}/{intent}")
    def correct(
        fact_id: str,
        intent: Literal["correct", "supersede"],
        payload: Correction,
        user=auth,
    ):
        return change(
            user["user_id"],
            intent.upper(),
            fact_id=fact_id,
            **payload.model_dump(exclude_none=True)
        )

    @router.delete("/{fact_id}")
    def delete(
        fact_id: str,
        request_id: str = Query(
            default_factory=lambda: uuid4().hex, min_length=1, max_length=128
        ),
        expected_generation: int | None = Query(None, ge=1),
        user=auth,
    ):
        from backend.storage.memory import delete_legacy

        owner = user["user_id"]
        if expected_generation is None:
            if delete_legacy(owner, fact_id):
                return {"ok": True}
            expected_generation = versions(owner, fact_id)[0]["generation"]
        change(
            owner,
            "DELETE",
            request_id=request_id,
            fact_id=fact_id,
            expected_generation=expected_generation,
        )
        return {"ok": True}

    return router
