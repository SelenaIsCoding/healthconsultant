"""Memory retrieval must update usage through psycopg's cursor API."""

from unittest.mock import Mock

from backend.db_utils import db_utils as database


def test_executemany_uses_cursor_and_closes_it():
    connection = Mock(spec=["cursor"])
    cursor = Mock()
    connection.cursor.return_value.__enter__ = Mock(return_value=cursor)
    connection.cursor.return_value.__exit__ = Mock(return_value=False)
    wrapper = database.PostgresConnection(connection)
    params = [("synthetic-time", "memory-1"), ("synthetic-time", "memory-2")]
    wrapper.executemany(
        "UPDATE memories SET last_used_at = ? WHERE memory_id = ?", params
    )
    cursor.executemany.assert_called_once_with(
        "UPDATE memories SET last_used_at = %s WHERE memory_id = %s", params
    )
    connection.cursor.return_value.__exit__.assert_called_once()


def test_memory_hit_updates_usage_commits_and_returns_memory(monkeypatch):
    row = {"memory_id": "synthetic-memory", "content": "Synthetic context"}
    connection = Mock()
    connection.execute.return_value.fetchall.return_value = [row]
    monkeypatch.setattr(database, "ensure_user", lambda _: None)
    monkeypatch.setattr(database, "get_db_conn", lambda: connection)
    monkeypatch.setattr(database, "memory_row_to_dict", lambda value: value)
    result = database.db_search_memories("synthetic-user", "synthetic query")
    assert result == [row]
    assert connection.executemany.call_args.args[1][0][1] == "synthetic-memory"
    connection.commit.assert_called_once()
    connection.close.assert_called_once()
