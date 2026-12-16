"""
db_utils package

统一导出数据库工具函数。
"""

from .db_utils import (
    FILE_RETENTION_DAYS,
    SESSION_TTL_DAYS,
    MessageRole,
    init_db,
    get_db_conn,
    dumps,
    safe_json_loads,
    now_iso,
    new_id,

    # user
    ensure_user,
    create_user,
    db_get_user,
    db_get_user_by_username,
    db_register_user,
    db_set_password_hash,
    db_update_user,
    db_delete_user,
    db_create_session,
    db_get_session_user,
    db_delete_session,

    # files
    db_create_file,
    db_get_file,
    db_list_files,
    db_delete_file,
    db_update_file,
    db_purge_expired_files,

    # conversation
    ensure_conversation,
    create_conversation,
    db_get_conversation,
    db_list_conversations,
    db_delete_empty_conversations,
    db_update_conversation,
    db_touch_conversation,
    db_delete_conversation,
    db_clear_conversation,

    # messages
    db_append_message,
    db_load_messages,
    db_load_recent_messages,
    db_delete_message,

    # agent state
    default_agent_state,
    db_load_agent_state,
    db_save_agent_state,
    db_reset_agent_state,

    # memory
    MemoryScope,
    MemoryCategory,
    db_upsert_memory,
    db_list_memories,
    db_search_memories,
    db_deactivate_memory,
    db_clear_memories,
    format_memories_for_prompt,

    # compatibility
    ensure_user_state,
    db_clear_user,

    # debug
    db_count_summary,
)

__all__ = [
    "FILE_RETENTION_DAYS",
    "SESSION_TTL_DAYS",
    "MessageRole",
    "init_db",
    "get_db_conn",
    "dumps",
    "safe_json_loads",
    "now_iso",
    "new_id",

    "ensure_user",
    "create_user",
    "db_get_user",
    "db_get_user_by_username",
    "db_register_user",
    "db_set_password_hash",
    "db_update_user",
    "db_delete_user",
    "db_create_session",
    "db_get_session_user",
    "db_delete_session",

    "db_create_file",
    "db_get_file",
    "db_list_files",
    "db_delete_file",
    "db_update_file",
    "db_purge_expired_files",

    "ensure_conversation",
    "create_conversation",
    "db_get_conversation",
    "db_list_conversations",
    "db_delete_empty_conversations",
    "db_update_conversation",
    "db_touch_conversation",
    "db_delete_conversation",
    "db_clear_conversation",

    "db_append_message",
    "db_load_messages",
    "db_load_recent_messages",
    "db_delete_message",

    "default_agent_state",
    "db_load_agent_state",
    "db_save_agent_state",
    "db_reset_agent_state",

    "MemoryScope",
    "MemoryCategory",
    "db_upsert_memory",
    "db_list_memories",
    "db_search_memories",
    "db_deactivate_memory",
    "db_clear_memories",
    "format_memories_for_prompt",

    "ensure_user_state",
    "db_clear_user",

    "db_count_summary",
]
