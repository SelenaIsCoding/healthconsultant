"""HTTP API routes for authentication, conversations, SSE responses, and files."""

import asyncio
import os
import json
import re
from typing import Any, AsyncIterator, Dict

import bcrypt
from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.responses import StreamingResponse, JSONResponse
from starlette.datastructures import UploadFile

from backend.api.memory_routes import memory_router
from backend.core.logging import logger
from backend.workflow.progress import progress_sink
from backend.attachments import lifecycle
from backend.db_utils import (
    create_conversation,
    db_append_message,
    db_create_session,
    db_delete_conversation,
    db_delete_empty_conversations,
    db_delete_session,
    db_get_conversation,
    db_get_file,
    db_get_session_user,
    db_get_user_by_username,
    db_list_conversations,
    db_list_files,
    db_load_messages,
    db_purge_expired_files,
    db_register_user,
    db_set_password_hash,
    db_update_conversation,
    db_update_user,
    new_id,
)
from backend.workflow.medical_graph import generate_answer_with_medical_graph
from backend.agents.agent_llm import OpenaiApi as LLMApi
from backend.schemas import (
    AuthPayload,
    ConversationPayload,
    FileConfirmationPayload,
    FileMetadataPayload,
    MessagePayload,
)
from backend.api.file_service import (
    FileValidationError,
    public_file_record,
)
from backend.storage.minio import ObjectStorageError
from backend.schemas import (
    MAX_ATTACHMENT_SIZE_BYTES,
    MAX_TOTAL_ATTACHMENT_SIZE_BYTES,
)

router = APIRouter()
bearer_scheme = HTTPBearer(auto_error=False)


def public_user(user: Dict[str, Any]) -> Dict[str, Any]:
    metadata = dict(user.get("metadata") or {})
    metadata.pop("password", None)
    metadata.pop("password_hash", None)
    return {
        "user_id": user["user_id"],
        "username": user.get("username", ""),
        "display_name": user.get("display_name", ""),
        "email": user.get("email", ""),
        "metadata": metadata,
        "created_at": user.get("created_at", ""),
        "updated_at": user.get("updated_at", ""),
    }


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except (TypeError, ValueError):
        return False


def require_password(password: str) -> None:
    if len(password) < 8:
        raise HTTPException(status_code=422, detail="密码至少需要 8 个字符")
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(status_code=422, detail="密码不能超过 72 字节")


def session_response(user: Dict[str, Any]) -> Dict[str, Any]:
    token = db_create_session(user["user_id"])
    conversation_id = get_or_create_default_conversation(user["user_id"])
    return {
        "user": public_user(user),
        "conversation_id": conversation_id,
        "access_token": token,
        "token_type": "bearer",
    }


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> Dict[str, Any]:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要登录",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = db_get_session_user(credentials.credentials)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="登录已失效",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_conversation(user_id: str, conversation_id: str) -> Dict[str, Any]:
    conversation = db_get_conversation(user_id, conversation_id)
    if not conversation:
        # Do not reveal whether another user owns the identifier.
        raise HTTPException(status_code=404, detail="会话不存在")
    return conversation


def get_or_create_default_conversation(user_id: str) -> str:
    conversations = db_list_conversations(user_id, limit=1)
    if conversations:
        return conversations[0]["conversation_id"]
    db_delete_empty_conversations(user_id)
    return create_conversation(user_id, title="新对话")


async def generate_conversation_title(question: str, answer: str) -> str:
    """首次回答后让模型生成简短会话名，失败时使用问题摘要。"""
    prompt = (
        "请根据下面这轮健康咨询生成一个简洁的中文会话标题，10到18个字。"
        "只输出标题，不要引号、句号或解释。\n"
        f"用户：{question[:500]}\n助手：{answer[:800]}"
    )
    try:
        title = (
            (await LLMApi()._aask(prompt=prompt, temperature=0.2))
            .strip()
            .splitlines()[0]
        )
        title = re.sub(r"^[《\"“']|[》\"”'。]$", "", title).strip()
        if title:
            return title[:24]
    except Exception:
        logger.exception("[MedicalGraph][title] AI title generation failed")
    return re.sub(r"\s+", " ", question).strip()[:18] or "健康咨询"


def stream_chunk(text: str, size: int = 12):
    for start in range(0, len(text), size):
        yield text[start : start + size]


def sse_event(event: str, data: Dict[str, Any]) -> str:
    """Encode one Server-Sent Event using JSON as its data payload."""
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return f"event: {event}\ndata: {payload}\n\n"


def check_database():
    from backend.migrations.runner import configured_engine, require_current

    engine = configured_engine()
    try:
        require_current(engine)
    finally:
        engine.dispose()


@router.on_event("startup")
async def startup() -> None:
    check_database()
    db_purge_expired_files()
    await asyncio.to_thread(lifecycle.drain_cleanup)


@router.get("/api/health")
async def health() -> Dict[str, bool]:
    check_database()
    return {"ok": True}


@router.post("/api/auth/register")
async def register(payload: AuthPayload) -> Dict[str, Any]:
    require_password(payload.password)
    username = payload.username.strip()
    logger.info(f"[MedicalGraph][auth] register username={username}")
    if db_get_user_by_username(username):
        raise HTTPException(status_code=409, detail="用户名已存在，请直接登录")
    user = db_register_user(
        username=username,
        display_name=payload.display_name,
        email=payload.email,
        password_hash=hash_password(payload.password),
    )
    return session_response(user)


@router.post("/api/auth/login")
async def login(payload: AuthPayload) -> Dict[str, Any]:
    username = payload.username.strip()
    logger.info(f"[MedicalGraph][auth] login username={username}")
    user = db_get_user_by_username(username)
    if not user:
        raise HTTPException(status_code=401, detail="用户名或密码不正确")

    password_hash = user.get("password_hash", "")
    legacy_password = (user.get("metadata") or {}).get("password", "")
    valid = verify_password(payload.password, password_hash)
    if not valid and legacy_password and payload.password == legacy_password:
        clean_metadata = dict(user.get("metadata") or {})
        clean_metadata.pop("password", None)
        db_update_user(user["user_id"], metadata=clean_metadata)
        db_set_password_hash(user["user_id"], hash_password(payload.password))
        user = db_get_user_by_username(username) or user
        valid = True
    if not valid:
        raise HTTPException(status_code=401, detail="用户名或密码不正确")
    return session_response(user)


@router.post("/api/auth/logout")
async def logout(
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
    _: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, bool]:
    db_delete_session(credentials.credentials)
    return {"ok": True}


@router.get("/api/conversations")
async def list_conversations(
    user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    return {"conversations": db_list_conversations(user["user_id"])}


@router.post("/api/conversations")
async def create_conv(
    payload: ConversationPayload,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = user["user_id"]
    db_delete_empty_conversations(user_id)
    conversation_id = create_conversation(user_id, title=payload.title or "新对话")
    conversation = db_get_conversation(user_id, conversation_id)
    return {"conversation": conversation}


@router.put("/api/conversations/{conversation_id}")
async def update_conv(
    conversation_id: str,
    payload: ConversationPayload,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = user["user_id"]
    require_conversation(user_id, conversation_id)
    db_update_conversation(
        user_id, conversation_id, title=payload.title or "未命名对话"
    )
    return {"conversation": db_get_conversation(user_id, conversation_id)}


@router.delete("/api/conversations/{conversation_id}")
async def delete_conv(
    conversation_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, bool]:
    require_conversation(user["user_id"], conversation_id)
    db_delete_conversation(user["user_id"], conversation_id)
    return {"ok": True}


@router.get("/api/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    require_conversation(user["user_id"], conversation_id)
    return {"messages": db_load_messages(user["user_id"], conversation_id)}


@router.post("/api/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: str,
    payload: MessagePayload,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = user["user_id"]
    require_conversation(user_id, conversation_id)
    content = payload.content.strip()
    from backend.workflow.nodes import (
        pre_risk_check,
        route_after_pre_risk,
        emergency_answer,
    )
    from backend.skills.mental_support import assess_mental_crisis

    emergency = (
        route_after_pre_risk(await pre_risk_check({"user_input": content}))
        == "emergency"
    )
    emergency = emergency or assess_mental_crisis(content)["requires_crisis_routing"]
    authorized_ids = [] if emergency else payload.file_ids
    attachments = []
    for file_id in authorized_ids:
        record = db_get_file(user_id, file_id)
        if not record:
            raise HTTPException(status_code=404, detail=f"文件不存在: {file_id}")
        if record["status"] == "needs_confirmation":
            raise HTTPException(
                status_code=409,
                detail={"code": "OCR_CONFIRMATION_REQUIRED", "file_id": file_id},
            )
        if record["status"] != "ready":
            raise HTTPException(
                status_code=409,
                detail={
                    "code": "FILE_NOT_READY",
                    "file_id": file_id,
                    "status": record["status"],
                },
            )
        attachments.append(record)
    if (
        sum(item["size_bytes"] for item in attachments)
        > MAX_TOTAL_ATTACHMENT_SIZE_BYTES
    ):
        raise HTTPException(status_code=422, detail="附件总大小超过限制")

    logger.info(
        f"[MedicalGraph][message] send start user_id={user_id} "
        f"conversation_id={conversation_id} content_length={len(content)}"
    )
    from backend.api.knowledge_routes import factory
    from backend.health.service import safe_files
    from backend.workflow.turns import start, finish
    from sqlalchemy import text
    import hashlib, uuid

    key = payload.request_id or uuid.uuid4().hex
    from backend.skill_runtime.permissions import capabilities
    from backend.skill_runtime.repository import (
        reserve,
        commit_run,
        record_response,
        replay_ids,
    )

    options = payload.model_dump(
        mode="json",
        exclude={"content", "request_id", "file_ids"},
        exclude_none=True,
        exclude_defaults=True,
    )
    signature = [content, payload.file_ids]
    if options:
        signature.append(options)
    digest = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
    lease = None
    with factory().begin() as db:
        if capabilities()["enabled"]:
            db.execute(
                text(
                    "SELECT 1 FROM conversations WHERE conversation_id=:c AND user_id=:u FOR UPDATE"
                ),
                dict(c=conversation_id, u=user_id),
            )
        version, previous = start(db, user_id, conversation_id, key, digest)
        revisions = {
            f: db.scalar(
                text("SELECT count(*) FROM report_corrections WHERE file_id=:f"),
                dict(f=f),
            )
            for f in authorized_ids
        }
        photos = [
            f for f in attachments
            if f["file_id"] in payload.vision_file_ids
            and f.get("mime_type") in ("image/jpeg", "image/png")
            and not (f.get("metadata") or {}).get("report")
        ]
        if not emergency and len(photos) != len(payload.vision_file_ids):
            raise HTTPException(400, "仅可授权普通照片，报告请通过指标核对流程处理")
        from backend.skills.package_label import package_candidates

        labels = package_candidates(content, attachments)
        attachments = safe_files(db, user_id, attachments)
        response_ids = (
            replay_ids(db, user_id, conversation_id, key, revisions)
            if previous is not None
            else []
        )
        if previous is None and not emergency:
            if capabilities()["enabled"]:
                lease = reserve(db, user_id, conversation_id, key, digest, payload)
                if lease.get("in_progress"):
                    return JSONResponse(lease, status_code=202)
                if any(
                    revisions.get(k) != v
                    for k, v in lease["graph"].get("files", {}).items()
                ):
                    raise HTTPException(409, "报告版本已变更")
            elif set(options) - {"vision_file_ids"}:
                raise HTTPException(409, "技能已关闭，请清除选择后重试")
    if previous is not None:
        return dict(
            answer=previous,
            response_message_ids=response_ids,
            messages=db_load_messages(user_id, conversation_id),
            conversations=db_list_conversations(user_id),
        )
    descriptions = []
    state = None
    result = {}
    try:
        if emergency:
            urgent = await emergency_answer({"user_input": content})
            result = dict(
                messages=urgent["assistant_messages"],
                requires_emergency=True,
                risk_level="high",
                turn_state={},
                execution_steps=[
                    dict(
                        type="progress",
                        step="emergency_answer",
                        label="提供紧急安全提示",
                        status="completed",
                    )
                ],
            )
        else:
            from backend.workflow.progress import turn_guard
            from backend.skill_runtime.repository import check_lease

            if lease:
                lease["files"] = revisions
                token = turn_guard.set(
                    lambda state: check_lease(factory(), lease, state)
                )
            try:
                if photos:
                    from backend.agents.vision import describe_photo

                    outputs = await asyncio.gather(
                        *(describe_photo(photo, content) for photo in photos),
                        return_exceptions=True,
                    )
                    descriptions = [v for v in outputs if isinstance(v, dict)]
                result = await generate_answer_with_medical_graph(
                    **({"photo_descriptions": descriptions} if descriptions else {}),
                    **({"package_labels": labels} if labels else {}),
                    user_id=user_id,
                    conversation_id=conversation_id,
                    content=content,
                    attachments=attachments,
                    include_metadata=True,
                    defer=True,
                    **({"skill_context": lease["context"]} if lease else {}),
                )
            finally:
                if lease:
                    turn_guard.reset(token)
        if isinstance(result, dict):
            state = result.get("turn_state")
            assistant_messages = result.get("messages", [])
            risk_level = result.get("risk_level", "low")
            execution_steps = result.get("execution_steps", [])
            sources = result.get("sources", [])
            response_status = result.get("response_status", "completed")
            requires_emergency = result.get("requires_emergency", risk_level == "high")
        else:
            assistant_messages = result
            risk_level = "low"
            execution_steps = []
            sources = []
            response_status = "completed"
            requires_emergency = risk_level == "high"
    except HTTPException:
        raise
    except Exception:
        logger.exception(
            f"[MedicalGraph][message] graph_failed user_id={user_id} "
            f"conversation_id={conversation_id}"
        )
        assistant_messages = [
            "我暂时无法完成完整 Agent 流程。如果你出现胸痛、呼吸困难、意识异常、"
            "剧烈疼痛、持续高热或症状明显加重，请及时线下就医。"
        ]
        risk_level = "unknown"
        execution_steps = []
        sources = []
        response_status = "failed"
        requires_emergency = False
    if len(descriptions) < len(photos) and not requires_emergency:
        assistant_messages.append("部分照片未能完成云端识别，请稍后重试。")
    if (
        payload.file_ids
        and set(payload.file_ids) - set(labels) - {f["file_id"] for f in attachments + photos}
        and not requires_emergency
    ):
        assistant_messages.append(
            "部分附件未参与分析。照片需本轮授权，报告请在健康档案中核对指标与云端授权。"
        )
    with factory().begin() as db:
        if attachments and not db.scalar(
            text("SELECT cloud_reports FROM users WHERE user_id=:u FOR SHARE"),
            dict(u=user_id),
        ):
            raise HTTPException(409, "云端授权已变更")
        if requires_emergency:
            db.execute(
                text(
                    """UPDATE skill_runs SET status='escalated',revision=revision+1,pending_json='{}',updated_at=now()
            WHERE user_id=:u AND conversation_id=:c AND status IN ('running','waiting_confirmation','waiting_input','waiting_review')
            AND id::text<>:r"""
                ),
                dict(u=user_id, c=conversation_id, r=str(lease["r"]) if lease else ""),
            )
        extra = (
            commit_run(db, lease, result if isinstance(result, dict) else {}, revisions)
            if lease
            else {}
        )
        metadata = dict(
            **extra,
            risk_level=risk_level,
            execution_steps=execution_steps,
            sources=sources,
            response_status=response_status,
            requires_emergency=requires_emergency,
        )
        finish(
            db,
            user_id,
            conversation_id,
            key,
            digest,
            version,
            content,
            revisions,
            assistant_messages,
            metadata,
            state,
        )
        if lease:
            record_response(db, lease, metadata["run_id"])
        db.execute(
            text(
                "UPDATE conversations SET title=:title WHERE conversation_id=:c AND title IN ('','新对话','未命名对话')"
            ),
            dict(title=content[:24], c=conversation_id),
        )
    return {
        "answer": "\n\n".join(assistant_messages),
        "messages": db_load_messages(user_id, conversation_id),
        "conversations": db_list_conversations(user_id),
    }


@router.post("/api/conversations/{conversation_id}/messages/stream")
async def send_message_stream(
    conversation_id: str,
    payload: MessagePayload,
    user: Dict[str, Any] = Depends(get_current_user),
) -> StreamingResponse:
    """以 SSE 返回回答增量，最终 done 事件携带持久化状态。"""

    async def event_stream() -> AsyncIterator[str]:
        yield sse_event("start", {"type": "start"})
        queue = asyncio.Queue()
        token = progress_sink.set(queue.put_nowait)
        producer = asyncio.create_task(send_message(conversation_id, payload, user))
        progress_sink.reset(token)
        try:
            while not producer.done() or not queue.empty():
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=0.25)
                except asyncio.TimeoutError:
                    continue
                yield sse_event("progress", event)
            response = await producer
            if isinstance(response, JSONResponse) and response.status_code == 202:
                yield sse_event(
                    "done", dict(type="done", status=202, **json.loads(response.body))
                )
                return
            answer = response["answer"]
            ids = response.get("response_message_ids")
            persisted = next(
                (
                    m
                    for m in reversed(response["messages"])
                    if not ids or m["message_id"] in ids
                ),
                {},
            )
            risk_level = (persisted.get("metadata") or {}).get("risk_level", "low")
            for chunk in stream_chunk(answer):
                yield sse_event("delta", {"type": "delta", "content": chunk})
                await asyncio.sleep(0)
            yield sse_event(
                "done",
                {
                    "type": "done",
                    "risk_level": risk_level,
                    "messages": response["messages"],
                    "conversations": response["conversations"],
                },
            )
        except HTTPException as exc:
            yield sse_event(
                "error",
                {
                    "type": "error",
                    "status": exc.status_code,
                    "code": (
                        exc.detail.get("code", "REQUEST_FAILED")
                        if isinstance(exc.detail, dict)
                        else f"HTTP_{exc.status_code}"
                    ),
                    "message": str(exc.detail),
                },
            )
        except asyncio.CancelledError:
            logger.info(
                f"[MedicalGraph][message] stream_disconnected user_id={user['user_id']} "
                f"conversation_id={conversation_id}"
            )
            raise
        except Exception:
            logger.exception(
                f"[MedicalGraph][message] stream_failed user_id={user['user_id']} "
                f"conversation_id={conversation_id}"
            )
            yield sse_event(
                "error",
                {
                    "type": "error",
                    "status": 500,
                    "code": "STREAM_FAILED",
                    "message": "生成回答失败，请稍后重试",
                },
            )
        finally:
            if not producer.done():
                producer.add_done_callback(
                    lambda task: None if task.cancelled() else task.exception()
                )

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


router.include_router(memory_router(get_current_user))


@router.get("/api/files")
async def list_files(
    user: Dict[str, Any] = Depends(get_current_user)
) -> Dict[str, Any]:
    return {
        "files": [public_file_record(item) for item in db_list_files(user["user_id"])]
    }


@router.post("/api/files")
async def create_file_metadata(
    request: Request,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    user_id = user["user_id"]
    if not request.headers.get("content-type", "").startswith("multipart/form-data"):
        try:
            payload = FileMetadataPayload.model_validate(await request.json())
        except ValueError as exc:
            raise HTTPException(422, "无效的文件元数据") from exc
        record, _ = await file_operation(
            lifecycle.reserve,
            user_id,
            payload.name,
            payload.mime_type,
            payload.size_bytes,
        )
        return {"file": public_file_record(record)}
    form = await request.form()
    file = form.get("file")
    if not isinstance(file, UploadFile):
        raise HTTPException(status_code=422, detail="multipart 请求缺少 file 字段")
    body = bytearray()
    while chunk := await file.read(1024 * 1024):
        body.extend(chunk)
        if len(body) > MAX_ATTACHMENT_SIZE_BYTES:
            raise HTTPException(
                status_code=413,
                detail=f"文件不能超过 {MAX_ATTACHMENT_SIZE_BYTES} 字节",
            )
    data = bytes(body)
    mime_type = (file.content_type or "").split(";", 1)[0].lower()
    record, duplicate = await file_operation(
        lifecycle.upload, user_id, file.filename or "unnamed", mime_type, data
    )
    return {
        "file": public_file_record(record),
        **({"duplicate": True} if duplicate else {}),
    }


async def file_operation(operation, *args):
    try:
        return await asyncio.to_thread(operation, *args)
    except FileValidationError as exc:
        raise HTTPException(422, str(exc)) from exc
    except lifecycle.FileConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(404, "文件不存在") from exc
    except ObjectStorageError as exc:
        raise HTTPException(503, "文件存储暂不可用") from exc


@router.get("/api/files/{file_id}")
async def get_file(
    file_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    file_record = db_get_file(user["user_id"], file_id)
    if not file_record:
        raise HTTPException(status_code=404, detail="文件不存在")
    return {"file": public_file_record(file_record)}


@router.post("/api/files/{file_id}/confirm")
async def confirm_file_ocr(
    file_id: str,
    payload: FileConfirmationPayload,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, Any]:
    record = await file_operation(lifecycle.confirm, user["user_id"], file_id, payload)
    return {"file": public_file_record(record)}


@router.delete("/api/files/{file_id}")
async def delete_file(
    file_id: str,
    user: Dict[str, Any] = Depends(get_current_user),
) -> Dict[str, bool]:
    await file_operation(lifecycle.remove, user["user_id"], file_id)
    return {"ok": True}
