"""
db_utils.py

PostgreSQL 持久化工具模块，用于 AI 健康咨询 Agent。

支持：
1. 记录用户信息 users
2. 区分不同对话 conversations
3. 保存每个对话的聊天消息 messages
4. 保存每个对话的 Agent 临时状态 agent_session_state

设计关系：
users.user_id
  └── conversations.conversation_id
        ├── messages
        └── agent_session_state
"""

from __future__ import annotations

import json
import hashlib
import os
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional

MessageRole = Literal["user", "assistant", "system", "tool"]
MemoryScope = Literal["user", "conversation"]
MemoryCategory = Literal["profile", "preference", "medical", "constraint", "context"]
SESSION_TTL_DAYS = int(os.getenv("CONSULTANT_SESSION_TTL_DAYS", "7"))
FILE_RETENTION_DAYS = int(os.getenv("CONSULTANT_FILE_RETENTION_DAYS", "30"))


def dumps(obj: Any) -> str:
    """将对象序列化为 JSON 字符串，保证中文不转义。"""
    return json.dumps(obj, ensure_ascii=False)


def safe_json_loads(text: Any, default: Any) -> Any:
    """安全解析 JSON，失败时返回 default。"""
    if text is None:
        return default
    if isinstance(text, (dict, list)):
        return text
    try:
        return json.loads(str(text))
    except Exception:
        return default


def now_iso() -> str:
    """返回 UTC ISO 时间字符串。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def token_digest(token: str) -> str:
    """Return the non-reversible representation persisted for session tokens."""
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_id() -> str:
    """生成 UUID 字符串。"""
    return str(uuid.uuid4())


class PostgresConnection:
    """Small compatibility wrapper for the module's DB-API style queries."""

    def __init__(self, connection) -> None:
        self._connection = connection

    @staticmethod
    def _sql(statement: str) -> str:
        return statement.replace("?", "%s")

    def execute(self, statement: str, parameters=()):
        return self._connection.execute(self._sql(statement), parameters)

    def executemany(self, statement: str, parameters) -> None:
        # psycopg 3 exposes executemany on Cursor, not Connection.
        with self._connection.cursor() as cursor:
            cursor.executemany(self._sql(statement), parameters)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()


def get_db_conn() -> PostgresConnection:
    """获取 PostgreSQL 连接。"""
    database_url = os.getenv("APP_DATABASE_URL") or os.getenv("RAG_DATABASE_URL")
    if not database_url:
        raise ValueError("APP_DATABASE_URL or RAG_DATABASE_URL must be configured")
    database_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as exc:
        raise RuntimeError("psycopg is required for application persistence") from exc
    return PostgresConnection(psycopg.connect(database_url, row_factory=dict_row))


def init_db() -> None:
    """Explicit compatibility entry point for local setup and test fixtures."""
    from backend.migrations.runner import configured_engine, upgrade

    engine = configured_engine()
    try:
        upgrade(engine)
    finally:
        engine.dispose()


# ============================================================
# User 相关
# ============================================================


def ensure_user(
    user_id: str,
    username: str = "",
    display_name: str = "",
    email: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """确保用户存在；已存在时更新非空字段。"""
    if not user_id:
        raise ValueError("user_id 不能为空")

    metadata = metadata or {}
    now = now_iso()

    conn = get_db_conn()
    try:
        conn.execute(
            """
            INSERT INTO users (
                user_id, username, display_name, email, metadata, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(user_id) DO UPDATE SET
                username = CASE WHEN excluded.username != '' THEN excluded.username ELSE users.username END,
                display_name = CASE WHEN excluded.display_name != '' THEN excluded.display_name ELSE users.display_name END,
                email = CASE WHEN excluded.email != '' THEN excluded.email ELSE users.email END,
                metadata = CASE WHEN excluded.metadata != '{}' THEN excluded.metadata ELSE users.metadata END,
                updated_at = excluded.updated_at
            """,
            (
                user_id,
                username or "",
                display_name or "",
                email or "",
                dumps(metadata),
                now,
                now,
            ),
        )
        conn.commit()
        return user_id
    finally:
        conn.close()


def create_user(
    username: str = "",
    display_name: str = "",
    email: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    user_id: Optional[str] = None,
) -> str:
    """创建用户并返回 user_id。"""
    user_id = user_id or new_id()
    return ensure_user(user_id, username, display_name, email, metadata)


def db_get_user(user_id: str) -> Optional[Dict[str, Any]]:
    """读取用户信息。"""
    if not user_id:
        return None
    conn = get_db_conn()
    try:
        row = conn.execute(
            """
            SELECT user_id, username, display_name, email, password_hash,
                   metadata, created_at, updated_at
            FROM users
            WHERE user_id = ?
            """,
            (user_id,),
        ).fetchone()
        if not row:
            return None
        return {
            "user_id": row["user_id"],
            "username": row["username"],
            "display_name": row["display_name"],
            "email": row["email"],
            "password_hash": row["password_hash"],
            "metadata": safe_json_loads(row["metadata"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        conn.close()


def db_get_user_by_username(username: str) -> Optional[Dict[str, Any]]:
    """通过 username 读取注册用户。"""
    username = (username or "").strip()
    if not username:
        return None
    conn = get_db_conn()
    try:
        row = conn.execute(
            """
            SELECT user_id
            FROM users
            WHERE username = ?
            """,
            (username,),
        ).fetchone()
        if not row:
            return None
    finally:
        conn.close()
    return db_get_user(row["user_id"])


def db_register_user(
    username: str,
    display_name: str = "",
    email: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    password_hash: str = "",
) -> Dict[str, Any]:
    """
    注册用户。用户名冲突由调用方在进入此函数前处理。
    """
    username = (username or "").strip()
    if not username:
        raise ValueError("username 不能为空")

    existing = db_get_user_by_username(username)
    if existing:
        db_update_user(
            existing["user_id"],
            username=username,
            display_name=display_name or None,
            email=email or None,
            metadata=metadata,
        )
        return db_get_user(existing["user_id"]) or existing

    user_id = create_user(
        username=username,
        display_name=display_name,
        email=email,
        metadata=metadata,
    )
    conn = get_db_conn()
    try:
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?",
            (password_hash, now_iso(), user_id),
        )
        conn.commit()
    finally:
        conn.close()
    return db_get_user(user_id) or {"user_id": user_id, "username": username}


def db_set_password_hash(user_id: str, password_hash: str) -> None:
    """Set a password verifier without storing the plaintext password."""
    conn = get_db_conn()
    try:
        conn.execute(
            "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?",
            (password_hash, now_iso(), user_id),
        )
        conn.commit()
    finally:
        conn.close()


def db_create_session(user_id: str) -> str:
    """Create a server-side session and return its one-time plaintext token."""
    token = secrets.token_urlsafe(32)
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=SESSION_TTL_DAYS)
    conn = get_db_conn()
    try:
        conn.execute(
            """
            INSERT INTO auth_sessions (
                session_id, token_hash, user_id, expires_at, created_at, last_used_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                new_id(),
                token_digest(token),
                user_id,
                expires_at.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return token


def db_get_session_user(token: str) -> Optional[Dict[str, Any]]:
    """Resolve an unexpired session token and refresh its last-used time."""
    if not token:
        return None
    now = now_iso()
    conn = get_db_conn()
    try:
        row = conn.execute(
            """
            SELECT user_id FROM auth_sessions
            WHERE token_hash = ? AND expires_at > ?
            """,
            (token_digest(token), now),
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE auth_sessions SET last_used_at = ? WHERE token_hash = ?",
            (now, token_digest(token)),
        )
        conn.commit()
    finally:
        conn.close()
    return db_get_user(row["user_id"])


def db_delete_session(token: str) -> None:
    if not token:
        return
    conn = get_db_conn()
    try:
        conn.execute(
            "DELETE FROM auth_sessions WHERE token_hash = ?", (token_digest(token),)
        )
        conn.commit()
    finally:
        conn.close()


def db_create_file(
    user_id: str,
    name: str,
    mime_type: str,
    size_bytes: int,
    storage_uri: str = "",
    status: str = "pending",
    sha256: str = "",
    page_count: int = 0,
    metadata: Optional[Dict[str, Any]] = None,
    file_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Persist user-owned file metadata with the configured retention period."""
    file_id = file_id or new_id()
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(days=FILE_RETENTION_DAYS)
    conn = get_db_conn()
    try:
        conn.execute(
            """
            INSERT INTO files (
                file_id, user_id, name, mime_type, size_bytes, storage_uri,
                expires_at, created_at, status, sha256, page_count, metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                file_id,
                user_id,
                name,
                mime_type,
                size_bytes,
                storage_uri,
                expires_at.isoformat(timespec="seconds"),
                now.isoformat(timespec="seconds"),
                status,
                sha256,
                page_count,
                dumps(metadata or {}),
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return db_get_file(user_id, file_id) or {}


def db_get_file(user_id: str, file_id: str) -> Optional[Dict[str, Any]]:
    conn = get_db_conn()
    try:
        row = conn.execute(
            "SELECT * FROM files WHERE user_id = ? AND file_id = ? AND expires_at > ?",
            (user_id, file_id, now_iso()),
        ).fetchone()
        return _file_row(row) if row else None
    finally:
        conn.close()


def db_list_files(user_id: str) -> List[Dict[str, Any]]:
    conn = get_db_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM files WHERE user_id = ? AND expires_at > ? ORDER BY created_at DESC",
            (user_id, now_iso()),
        ).fetchall()
        return [_file_row(row) for row in rows]
    finally:
        conn.close()


def db_delete_file(user_id: str, file_id: str) -> bool:
    conn = get_db_conn()
    try:
        cursor = conn.execute(
            "DELETE FROM files WHERE user_id = ? AND file_id = ?", (user_id, file_id)
        )
        conn.commit()
        return cursor.rowcount > 0
    finally:
        conn.close()


def _file_row(row: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(row)
    result["metadata"] = safe_json_loads(result.get("metadata"), {})
    return result


def db_update_file(
    user_id: str,
    file_id: str,
    *,
    status: str,
    page_count: int = 0,
    metadata: Optional[Dict[str, Any]] = None,
    error: str = "",
) -> Optional[Dict[str, Any]]:
    conn = get_db_conn()
    try:
        conn.execute(
            """UPDATE files SET status = ?, page_count = ?, metadata = ?, error = ?
               WHERE user_id = ? AND file_id = ?""",
            (status, page_count, dumps(metadata or {}), error, user_id, file_id),
        )
        conn.commit()
    finally:
        conn.close()
    return db_get_file(user_id, file_id)


def db_purge_expired_files() -> List[str]:
    """Delete expired metadata and return storage URIs for physical cleanup."""
    conn = get_db_conn()
    try:
        rows = conn.execute(
            "SELECT storage_uri FROM files WHERE expires_at <= ?", (now_iso(),)
        ).fetchall()
        conn.execute("DELETE FROM files WHERE expires_at <= ?", (now_iso(),))
        conn.commit()
        return [row["storage_uri"] for row in rows if row["storage_uri"]]
    finally:
        conn.close()


def db_update_user(
    user_id: str,
    username: Optional[str] = None,
    display_name: Optional[str] = None,
    email: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """更新用户信息。传 None 表示不更新该字段。"""
    if not user_id:
        raise ValueError("user_id 不能为空")
    ensure_user(user_id)
    current = db_get_user(user_id) or {}

    conn = get_db_conn()
    try:
        conn.execute(
            """
            UPDATE users
            SET username = ?, display_name = ?, email = ?, metadata = ?, updated_at = ?
            WHERE user_id = ?
            """,
            (
                current.get("username", "") if username is None else username,
                (
                    current.get("display_name", "")
                    if display_name is None
                    else display_name
                ),
                current.get("email", "") if email is None else email,
                dumps(current.get("metadata", {}) if metadata is None else metadata),
                now_iso(),
                user_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def db_delete_user(user_id: str) -> None:
    """删除用户，并级联删除该用户所有对话、消息和状态。"""
    if not user_id:
        return
    conn = get_db_conn()
    try:
        conn.execute("DELETE FROM users WHERE user_id = ?", (user_id,))
        conn.commit()
    finally:
        conn.close()


# ============================================================
# Conversation 相关
# ============================================================


def ensure_conversation(
    user_id: str,
    conversation_id: Optional[str] = None,
    title: str = "",
    metadata: Optional[Dict[str, Any]] = None,
) -> str:
    """确保对话存在；conversation_id 为空时自动创建并返回。"""
    if not user_id:
        raise ValueError("user_id 不能为空")

    ensure_user(user_id)

    conversation_id = conversation_id or new_id()
    metadata = metadata or {}
    now = now_iso()

    conn = get_db_conn()
    try:
        owner = conn.execute(
            "SELECT user_id FROM conversations WHERE conversation_id = ?",
            (conversation_id,),
        ).fetchone()
        if owner and owner["user_id"] != user_id:
            raise PermissionError("conversation does not belong to user")
        conn.execute(
            """
            INSERT INTO conversations (
                conversation_id, user_id, title, metadata, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                title = CASE WHEN excluded.title != '' THEN excluded.title ELSE conversations.title END,
                metadata = CASE WHEN excluded.metadata != '{}' THEN excluded.metadata ELSE conversations.metadata END,
                updated_at = excluded.updated_at
            """,
            (conversation_id, user_id, title or "", dumps(metadata), now, now),
        )

        conn.execute(
            """
            INSERT INTO agent_session_state (
                conversation_id, user_id, agent_history, scene_label, scene_attr,
                last_rag_debug, last_web_results, metadata, created_at, updated_at
            )
            VALUES (?, ?, '[]', '', '{}', '{}', '{}', '{}', ?, ?)
            ON CONFLICT(conversation_id) DO NOTHING
            """,
            (conversation_id, user_id, now, now),
        )

        conn.commit()
        return conversation_id
    finally:
        conn.close()


def create_conversation(
    user_id: str,
    title: str = "",
    metadata: Optional[Dict[str, Any]] = None,
    conversation_id: Optional[str] = None,
) -> str:
    """创建新对话并返回 conversation_id。"""
    return ensure_conversation(user_id, conversation_id or new_id(), title, metadata)


def db_get_conversation(user_id: str, conversation_id: str) -> Optional[Dict[str, Any]]:
    """读取对话信息。"""
    if not user_id or not conversation_id:
        return None
    conn = get_db_conn()
    try:
        row = conn.execute(
            """
            SELECT conversation_id, user_id, title, metadata, created_at, updated_at
            FROM conversations
            WHERE user_id = ? AND conversation_id = ?
            """,
            (user_id, conversation_id),
        ).fetchone()
        if not row:
            return None
        return {
            "conversation_id": row["conversation_id"],
            "user_id": row["user_id"],
            "title": row["title"],
            "metadata": safe_json_loads(row["metadata"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        conn.close()


def db_list_conversations(user_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    """列出某用户的对话，按更新时间倒序。"""
    if not user_id:
        return []
    ensure_user(user_id)
    conn = get_db_conn()
    try:
        rows = conn.execute(
            """
            SELECT
                c.conversation_id,
                c.user_id,
                c.title,
                c.metadata,
                c.created_at,
                c.updated_at,
                (SELECT COUNT(*) FROM messages m WHERE m.conversation_id = c.conversation_id) AS message_count
            FROM conversations c
            WHERE c.user_id = ?
              AND EXISTS (
                  SELECT 1 FROM messages m
                  WHERE m.conversation_id = c.conversation_id
                    AND m.user_id = c.user_id
              )
            ORDER BY c.updated_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [
            {
                "conversation_id": row["conversation_id"],
                "user_id": row["user_id"],
                "title": row["title"] or "未命名对话",
                "metadata": safe_json_loads(row["metadata"], {}),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
                "message_count": row["message_count"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def db_delete_empty_conversations(user_id: str) -> int:
    """删除用户尚未产生任何消息的占位会话。"""
    if not user_id:
        return 0
    conn = get_db_conn()
    try:
        cursor = conn.execute(
            """
            DELETE FROM conversations
            WHERE user_id = ?
              AND NOT EXISTS (
                  SELECT 1 FROM messages m
                  WHERE m.conversation_id = conversations.conversation_id
                    AND m.user_id = conversations.user_id
              )
            """,
            (user_id,),
        )
        conn.commit()
        return cursor.rowcount
    finally:
        conn.close()


def db_update_conversation(
    user_id: str,
    conversation_id: str,
    title: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """更新对话标题或 metadata。"""
    if not user_id or not conversation_id:
        raise ValueError("user_id 和 conversation_id 不能为空")
    ensure_conversation(user_id, conversation_id)
    current = db_get_conversation(user_id, conversation_id) or {}

    conn = get_db_conn()
    try:
        conn.execute(
            """
            UPDATE conversations
            SET title = ?, metadata = ?, updated_at = ?
            WHERE user_id = ? AND conversation_id = ?
            """,
            (
                current.get("title", "") if title is None else title,
                dumps(current.get("metadata", {}) if metadata is None else metadata),
                now_iso(),
                user_id,
                conversation_id,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def db_touch_conversation(user_id: str, conversation_id: str) -> None:
    """刷新对话更新时间。"""
    if not user_id or not conversation_id:
        return
    conn = get_db_conn()
    try:
        conn.execute(
            """
            UPDATE conversations
            SET updated_at = ?
            WHERE user_id = ? AND conversation_id = ?
            """,
            (now_iso(), user_id, conversation_id),
        )
        conn.commit()
    finally:
        conn.close()


def db_delete_conversation(user_id: str, conversation_id: str) -> None:
    """删除对话，并级联删除消息和 Agent 状态。"""
    if not user_id or not conversation_id:
        return
    conn = get_db_conn()
    try:
        conn.execute(
            "DELETE FROM conversations WHERE user_id = ? AND conversation_id = ?",
            (user_id, conversation_id),
        )
        conn.commit()
    finally:
        conn.close()


def db_clear_conversation(
    user_id: str,
    conversation_id: str,
    clear_messages: bool = True,
) -> None:
    """清空当前对话的消息和 Agent 临时状态，但保留 conversation。"""
    if not user_id or not conversation_id:
        return
    ensure_conversation(user_id, conversation_id)
    now = now_iso()

    conn = get_db_conn()
    try:
        if clear_messages:
            conn.execute(
                "DELETE FROM messages WHERE user_id = ? AND conversation_id = ?",
                (user_id, conversation_id),
            )

        conn.execute(
            """
            INSERT INTO agent_session_state (
                conversation_id, user_id, agent_history, scene_label, scene_attr,
                last_rag_debug, last_web_results, metadata, created_at, updated_at
            )
            VALUES (?, ?, '[]', '', '{}', '{}', '{}', '{}', ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                agent_history = '[]',
                scene_label = '',
                scene_attr = '{}',
                last_rag_debug = '{}',
                last_web_results = '{}',
                metadata = '{}',
                updated_at = excluded.updated_at
            """,
            (conversation_id, user_id, now, now),
        )
        db_touch_conversation(user_id, conversation_id)
        conn.commit()
    finally:
        conn.close()


# ============================================================
# Message 相关
# ============================================================


def _maybe_update_title_from_first_user_message(
    user_id: str, conversation_id: str, content: str
) -> None:
    """如果对话 title 为空，则用第一条用户消息生成标题。"""
    title = (content or "").strip().replace("\n", " ")[:30]
    if not title:
        return
    conn = get_db_conn()
    try:
        row = conn.execute(
            "SELECT title FROM conversations WHERE user_id = ? AND conversation_id = ?",
            (user_id, conversation_id),
        ).fetchone()
        if row and not row["title"]:
            conn.execute(
                """
                UPDATE conversations
                SET title = ?, updated_at = ?
                WHERE user_id = ? AND conversation_id = ?
                """,
                (title, now_iso(), user_id, conversation_id),
            )
            conn.commit()
    finally:
        conn.close()


def db_append_message(
    user_id: str,
    conversation_id: str,
    role: MessageRole,
    content: str,
    metadata: Optional[Dict[str, Any]] = None,
    message_id: Optional[str] = None,
) -> str:
    """追加消息，返回 message_id。"""
    if not user_id:
        raise ValueError("user_id 不能为空")
    if not conversation_id:
        raise ValueError("conversation_id 不能为空")
    if role not in ("user", "assistant", "system", "tool"):
        raise ValueError("role 必须是 user / assistant / system / tool 之一")

    ensure_conversation(user_id, conversation_id)
    message_id = message_id or new_id()
    metadata = metadata or {}
    now = now_iso()

    conn = get_db_conn()
    try:
        conn.execute(
            """
            INSERT INTO messages (
                message_id, conversation_id, user_id, role, content, metadata, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                message_id,
                conversation_id,
                user_id,
                role,
                content or "",
                dumps(metadata),
                now,
            ),
        )
        conn.execute(
            """
            UPDATE conversations
            SET updated_at = ?
            WHERE user_id = ? AND conversation_id = ?
            """,
            (now, user_id, conversation_id),
        )
        conn.commit()
    finally:
        conn.close()

    if role == "user":
        _maybe_update_title_from_first_user_message(user_id, conversation_id, content)
    return message_id


def db_load_messages(
    user_id: str,
    conversation_id: str,
    limit: Optional[int] = None,
    offset: int = 0,
) -> List[Dict[str, Any]]:
    """读取某个对话的消息，默认读取全部。"""
    if not user_id or not conversation_id:
        return []
    ensure_conversation(user_id, conversation_id)

    conn = get_db_conn()
    try:
        if limit is None:
            rows = conn.execute(
                """
                SELECT id, message_id, conversation_id, user_id, role, content, metadata, created_at
                FROM messages
                WHERE user_id = ? AND conversation_id = ?
                ORDER BY id ASC
                """,
                (user_id, conversation_id),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, message_id, conversation_id, user_id, role, content, metadata, created_at
                FROM messages
                WHERE user_id = ? AND conversation_id = ?
                ORDER BY id ASC
                LIMIT ? OFFSET ?
                """,
                (user_id, conversation_id, limit, offset),
            ).fetchall()

        return [
            {
                "id": row["id"],
                "message_id": row["message_id"],
                "conversation_id": row["conversation_id"],
                "user_id": row["user_id"],
                "role": row["role"],
                "content": row["content"],
                "metadata": safe_json_loads(row["metadata"], {}),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def db_load_recent_messages(
    user_id: str, conversation_id: str, limit: int = 20
) -> List[Dict[str, Any]]:
    """读取最近 N 条消息，并按时间正序返回。"""
    if not user_id or not conversation_id:
        return []
    ensure_conversation(user_id, conversation_id)

    conn = get_db_conn()
    try:
        rows = conn.execute(
            """
            SELECT id, message_id, conversation_id, user_id, role, content, metadata, created_at
            FROM messages
            WHERE user_id = ? AND conversation_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (user_id, conversation_id, limit),
        ).fetchall()
        rows = list(reversed(rows))
        return [
            {
                "id": row["id"],
                "message_id": row["message_id"],
                "conversation_id": row["conversation_id"],
                "user_id": row["user_id"],
                "role": row["role"],
                "content": row["content"],
                "metadata": safe_json_loads(row["metadata"], {}),
                "created_at": row["created_at"],
            }
            for row in rows
        ]
    finally:
        conn.close()


def db_delete_message(user_id: str, conversation_id: str, message_id: str) -> None:
    """删除某条消息。"""
    if not user_id or not conversation_id or not message_id:
        return
    conn = get_db_conn()
    try:
        conn.execute(
            """
            DELETE FROM messages
            WHERE user_id = ? AND conversation_id = ? AND message_id = ?
            """,
            (user_id, conversation_id, message_id),
        )
        conn.commit()
    finally:
        conn.close()


# ============================================================
# Agent State 相关
# ============================================================


def default_agent_state() -> Dict[str, Any]:
    """默认 Agent 临时状态。"""
    return {
        "agent_history": [],
        "scene_label": "",
        "scene_attr": {},
        "last_rag_debug": {},
        "last_web_results": {},
        "metadata": {},
    }


def db_load_agent_state(user_id: str, conversation_id: str) -> Dict[str, Any]:
    """读取某个 conversation 的 Agent 临时状态。"""
    if not user_id or not conversation_id:
        return default_agent_state()
    ensure_conversation(user_id, conversation_id)

    conn = get_db_conn()
    try:
        row = conn.execute(
            """
            SELECT *
            FROM agent_session_state
            WHERE user_id = ? AND conversation_id = ?
            """,
            (user_id, conversation_id),
        ).fetchone()
        if not row:
            return default_agent_state()
        return {
            "agent_history": safe_json_loads(row["agent_history"], []),
            "scene_label": row["scene_label"] or "",
            "scene_attr": safe_json_loads(row["scene_attr"], {}),
            "last_rag_debug": safe_json_loads(row["last_rag_debug"], {}),
            "last_web_results": safe_json_loads(row["last_web_results"], {}),
            "metadata": safe_json_loads(row["metadata"], {}),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }
    finally:
        conn.close()


def db_save_agent_state(
    user_id: str,
    conversation_id: str,
    agent_history: Optional[List[Dict[str, Any]]] = None,
    scene_label: Optional[str] = None,
    scene_attr: Optional[Dict[str, Any]] = None,
    last_rag_debug: Optional[Dict[str, Any]] = None,
    last_web_results: Optional[Dict[str, Any]] = None,
    metadata: Optional[Dict[str, Any]] = None,
) -> None:
    """
    保存某个 conversation 的 Agent 临时状态。
    传 None 表示保留旧值；显式传 [] / "" / {} 表示清空。
    """
    if not user_id:
        raise ValueError("user_id 不能为空")
    if not conversation_id:
        raise ValueError("conversation_id 不能为空")

    ensure_conversation(user_id, conversation_id)
    current = db_load_agent_state(user_id, conversation_id)

    new_agent_history = (
        current["agent_history"] if agent_history is None else agent_history
    )
    new_scene_label = current["scene_label"] if scene_label is None else scene_label
    new_scene_attr = current["scene_attr"] if scene_attr is None else scene_attr
    new_last_rag_debug = (
        current["last_rag_debug"] if last_rag_debug is None else last_rag_debug
    )
    new_last_web_results = (
        current["last_web_results"] if last_web_results is None else last_web_results
    )
    new_metadata = current["metadata"] if metadata is None else metadata

    now = now_iso()
    conn = get_db_conn()
    try:
        conn.execute(
            """
            INSERT INTO agent_session_state (
                conversation_id, user_id, agent_history, scene_label, scene_attr,
                last_rag_debug, last_web_results, metadata, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(conversation_id) DO UPDATE SET
                agent_history = excluded.agent_history,
                scene_label = excluded.scene_label,
                scene_attr = excluded.scene_attr,
                last_rag_debug = excluded.last_rag_debug,
                last_web_results = excluded.last_web_results,
                metadata = excluded.metadata,
                updated_at = excluded.updated_at
            """,
            (
                conversation_id,
                user_id,
                dumps(new_agent_history),
                new_scene_label,
                dumps(new_scene_attr),
                dumps(new_last_rag_debug),
                dumps(new_last_web_results),
                dumps(new_metadata),
                current.get("created_at") or now,
                now,
            ),
        )
        conn.execute(
            """
            UPDATE conversations
            SET updated_at = ?
            WHERE user_id = ? AND conversation_id = ?
            """,
            (now, user_id, conversation_id),
        )
        conn.commit()
    finally:
        conn.close()


def db_reset_agent_state(user_id: str, conversation_id: str) -> None:
    """只重置 Agent 临时状态，不删除聊天消息。"""
    db_save_agent_state(
        user_id=user_id,
        conversation_id=conversation_id,
        agent_history=[],
        scene_label="",
        scene_attr={},
        last_rag_debug={},
        last_web_results={},
        metadata={},
    )


# ============================================================
# Memory 相关
# ============================================================


def normalize_memory_category(category: str) -> MemoryCategory:
    """规范化记忆类型。"""
    if category in ("profile", "preference", "medical", "constraint", "context"):
        return category  # type: ignore[return-value]
    return "context"


def db_upsert_memory(
    user_id: str,
    content: str,
    category: MemoryCategory = "context",
    scope: MemoryScope = "user",
    conversation_id: str = "",
    source: str = "",
    importance: int = 3,
    tags: Optional[List[str]] = None,
    metadata: Optional[Dict[str, Any]] = None,
    memory_id: Optional[str] = None,
) -> str:
    """
    新增或更新一条长期记忆。

    如果 memory_id 为空，会按 user_id + category + content 做轻量去重。
    """
    if not user_id:
        raise ValueError("user_id 不能为空")
    content = (content or "").strip()
    if not content:
        raise ValueError("memory content 不能为空")

    ensure_user(user_id)
    category = normalize_memory_category(category)
    scope = "conversation" if scope == "conversation" else "user"
    importance = max(1, min(int(importance or 3), 5))
    tags = tags or []
    metadata = metadata or {}
    now = now_iso()

    conn = get_db_conn()
    try:
        existing = None
        if memory_id:
            owner = conn.execute(
                "SELECT user_id FROM memories WHERE memory_id = ?", (memory_id,)
            ).fetchone()
            if owner and owner["user_id"] != user_id:
                raise PermissionError("memory does not belong to user")
            existing = conn.execute(
                """
                SELECT memory_id, created_at
                FROM memories
                WHERE user_id = ? AND memory_id = ?
                """,
                (user_id, memory_id),
            ).fetchone()
        else:
            existing = conn.execute(
                """
                SELECT memory_id, created_at
                FROM memories
                WHERE user_id = ? AND category = ? AND content = ?
                """,
                (user_id, category, content),
            ).fetchone()

        memory_id = memory_id or (existing["memory_id"] if existing else new_id())
        created_at = existing["created_at"] if existing else now

        conn.execute(
            """
            INSERT INTO memories (
                memory_id, user_id, scope, conversation_id, category, content,
                source, importance, tags, metadata, is_active, created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            ON CONFLICT(memory_id) DO UPDATE SET
                scope = excluded.scope,
                conversation_id = excluded.conversation_id,
                category = excluded.category,
                content = excluded.content,
                source = excluded.source,
                importance = excluded.importance,
                tags = excluded.tags,
                metadata = excluded.metadata,
                is_active = 1,
                updated_at = excluded.updated_at
            """,
            (
                memory_id,
                user_id,
                scope,
                conversation_id or "",
                category,
                content,
                source or "",
                importance,
                dumps(tags),
                dumps(metadata),
                created_at,
                now,
            ),
        )
        conn.commit()
        return memory_id
    finally:
        conn.close()


def db_list_memories(
    user_id: str,
    active_only: bool = True,
    limit: int = 50,
) -> List[Dict[str, Any]]:
    """列出用户长期记忆。"""
    if not user_id:
        return []
    ensure_user(user_id)
    conn = get_db_conn()
    try:
        where_active = "AND is_active = 1" if active_only else ""
        rows = conn.execute(
            f"""
            SELECT *
            FROM memories
            WHERE user_id = ? {where_active}
            ORDER BY importance DESC, updated_at DESC
            LIMIT ?
            """,
            (user_id, limit),
        ).fetchall()
        return [memory_row_to_dict(row) for row in rows]
    finally:
        conn.close()


def db_search_memories(
    user_id: str,
    query: str,
    limit: int = 8,
    conversation_id: str = "",
) -> List[Dict[str, Any]]:
    """
    用 PostgreSQL 做轻量记忆检索。

    不是向量库，但对本地 Demo 足够稳定：关键词命中 + 重要性 + 更新时间排序。
    """
    if not user_id:
        return []
    ensure_user(user_id)
    query_terms = [
        term.strip()
        for term in (query or "").replace("，", " ").replace(",", " ").split()
        if term.strip()
    ]

    conn = get_db_conn()
    try:
        if query_terms:
            like_sql = " OR ".join(
                ["content LIKE ? OR tags LIKE ?" for _ in query_terms]
            )
            params: List[Any] = [user_id]
            for term in query_terms:
                params.extend([f"%{term}%", f"%{term}%"])
            params.extend([conversation_id or "", limit])
            rows = conn.execute(
                f"""
                SELECT *
                FROM memories
                WHERE user_id = ?
                  AND is_active = 1
                  AND ({like_sql}
                       OR scope = 'user'
                       OR conversation_id = ?)
                ORDER BY importance DESC, updated_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT *
                FROM memories
                WHERE user_id = ? AND is_active = 1
                ORDER BY importance DESC, updated_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()

        memories = [memory_row_to_dict(row) for row in rows]
        if memories:
            now = now_iso()
            conn.executemany(
                """
                UPDATE memories
                SET last_used_at = ?
                WHERE memory_id = ?
                """,
                [(now, memory["memory_id"]) for memory in memories],
            )
            conn.commit()
        return memories
    finally:
        conn.close()


def db_deactivate_memory(user_id: str, memory_id: str) -> None:
    """停用一条记忆，保留审计信息。"""
    if not user_id or not memory_id:
        return
    conn = get_db_conn()
    try:
        conn.execute(
            """
            UPDATE memories
            SET is_active = 0, updated_at = ?
            WHERE user_id = ? AND memory_id = ?
            """,
            (now_iso(), user_id, memory_id),
        )
        conn.commit()
    finally:
        conn.close()


def db_clear_memories(user_id: str) -> None:
    """停用用户全部记忆。"""
    if not user_id:
        return
    conn = get_db_conn()
    try:
        conn.execute(
            """
            UPDATE memories
            SET is_active = 0, updated_at = ?
            WHERE user_id = ?
            """,
            (now_iso(), user_id),
        )
        conn.commit()
    finally:
        conn.close()


def memory_row_to_dict(row: Dict[str, Any]) -> Dict[str, Any]:
    """PostgreSQL row -> dict。"""
    return {
        "memory_id": row["memory_id"],
        "user_id": row["user_id"],
        "scope": row["scope"],
        "conversation_id": row["conversation_id"],
        "category": row["category"],
        "content": row["content"],
        "source": row["source"],
        "importance": row["importance"],
        "tags": safe_json_loads(row["tags"], []),
        "metadata": safe_json_loads(row["metadata"], {}),
        "is_active": bool(row["is_active"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "last_used_at": row["last_used_at"],
    }


def format_memories_for_prompt(memories: List[Dict[str, Any]]) -> str:
    """将记忆格式化成适合注入 Agent 历史的 Claude Code 风格上下文。"""
    if not memories:
        return ""
    lines = [
        "以下是关于该用户的长期记忆。把它当作持久背景，只在与当前问题相关时使用；不要向用户逐字复述。"
    ]
    for memory in memories:
        category = memory.get("category", "context")
        content = memory.get("content", "")
        lines.append(f"- [{category}] {content}")
    return "\n".join(lines)


# ============================================================
# 兼容旧函数名：可选
# ============================================================


def ensure_user_state(user_id: str, conversation_id: Optional[str] = None) -> str:
    """兼容旧版 ensure_user_state；新版返回 conversation_id。"""
    return ensure_conversation(user_id=user_id, conversation_id=conversation_id)


def db_clear_user(user_id: str, clear_ui_history: bool = True) -> None:
    """
    清空某个用户的数据。
    clear_ui_history=True：删除该用户所有 conversations/messages/state。
    clear_ui_history=False：只重置所有对话的 Agent 临时状态。
    """
    if not user_id:
        return
    ensure_user(user_id)

    conn = get_db_conn()
    try:
        if clear_ui_history:
            conn.execute("DELETE FROM conversations WHERE user_id = ?", (user_id,))
            conn.commit()
        else:
            rows = conn.execute(
                "SELECT conversation_id FROM conversations WHERE user_id = ?",
                (user_id,),
            ).fetchall()
            conn.close()
            for row in rows:
                db_reset_agent_state(user_id, row["conversation_id"])
            return
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ============================================================
# 调试辅助
# ============================================================


def db_count_summary(user_id: Optional[str] = None) -> Dict[str, int]:
    """返回数据库数量统计，便于调试。"""
    conn = get_db_conn()
    try:
        if user_id:
            users_count = conn.execute(
                "SELECT COUNT(*) AS n FROM users WHERE user_id = ?", (user_id,)
            ).fetchone()["n"]
            conversations_count = conn.execute(
                "SELECT COUNT(*) AS n FROM conversations WHERE user_id = ?", (user_id,)
            ).fetchone()["n"]
            messages_count = conn.execute(
                "SELECT COUNT(*) AS n FROM messages WHERE user_id = ?", (user_id,)
            ).fetchone()["n"]
            states_count = conn.execute(
                "SELECT COUNT(*) AS n FROM agent_session_state WHERE user_id = ?",
                (user_id,),
            ).fetchone()["n"]
            memories_count = conn.execute(
                "SELECT COUNT(*) AS n FROM memories WHERE user_id = ?", (user_id,)
            ).fetchone()["n"]
        else:
            users_count = conn.execute("SELECT COUNT(*) AS n FROM users").fetchone()[
                "n"
            ]
            conversations_count = conn.execute(
                "SELECT COUNT(*) AS n FROM conversations"
            ).fetchone()["n"]
            messages_count = conn.execute(
                "SELECT COUNT(*) AS n FROM messages"
            ).fetchone()["n"]
            states_count = conn.execute(
                "SELECT COUNT(*) AS n FROM agent_session_state"
            ).fetchone()["n"]
            memories_count = conn.execute(
                "SELECT COUNT(*) AS n FROM memories"
            ).fetchone()["n"]

        return {
            "users": users_count,
            "conversations": conversations_count,
            "messages": messages_count,
            "agent_session_state": states_count,
            "memories": memories_count,
        }
    finally:
        conn.close()


if __name__ == "__main__":
    print("PostgreSQL business database initialized")
    print(db_count_summary())
