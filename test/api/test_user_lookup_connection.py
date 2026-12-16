"""User lookups must release transactions before starting another lookup."""

import pytest

from backend.db_utils import db_utils as database


@pytest.mark.parametrize("lookup", ["username", "session"])
def test_nested_user_lookup_closes_connection_first(monkeypatch, lookup):
    class Connection:
        closed = False

        def execute(self, *_):
            return self

        def fetchone(self):
            return {"user_id": "synthetic-user-id"}

        def commit(self):
            pass

        def close(self):
            self.closed = True

    connection = Connection()
    monkeypatch.setattr(database, "init_db", lambda: None)
    monkeypatch.setattr(database, "get_db_conn", lambda: connection)

    def get_user(user_id):
        assert connection.closed, "Open transaction can block init_db on users"
        return {"user_id": user_id}

    monkeypatch.setattr(database, "db_get_user", get_user)
    function = (
        database.db_get_user_by_username
        if lookup == "username"
        else database.db_get_session_user
    )
    assert function("synthetic-value") == {"user_id": "synthetic-user-id"}
