from datetime import datetime, timezone

from backend.long_memory.context import build_context


def measurement(version, day, value):
    return dict(
        subject="self",
        version_id=version,
        kind="health",
        predicate="体重",
        value=value,
        observed_at=datetime(2025, 1, day, tzinfo=timezone.utc) if day else None,
        unit="kg",
        source_type="report",
        source_id=version,
        status="confirmed",
    )


def test_trend_preserves_events_and_explains_unknown_dates():
    old = measurement("a", 1, 80)
    new = measurement("b", 2, 76)
    prompt, trace = build_context(
        {"user": "体重趋势"}, [new, old, new, measurement("x", None, 75)], count=len
    )
    assert [row["value"] for row in prompt["measurements"]] == [80, 76]
    assert "日期" in str(prompt["missing"])
    assert "75" not in str(prompt)
    assert trace["versions"] == ["a", "b"]


def test_dynamic_budget_borrows_space_without_splitting_facts():
    import pytest

    base = {"user": "偏好", "risk": {"warning": "保留"}}
    pref = dict(measurement("s", 1, "简洁" * 530), kind="semantic", predicate="偏好")
    fixed, _ = build_context(base, [pref], count=len, dynamic=False)
    dynamic, trace = build_context(base, [pref], count=len)
    assert not fixed["personal"]
    assert dynamic["personal"][0]["value"] == pref["value"]
    assert trace["used"] == len(str(dynamic))
    with pytest.raises(ValueError):
        build_context(base, [], count=len, limit=5)


def test_answer_discarded_after_revocation(monkeypatch):
    import asyncio
    from backend.workflow.nodes import compose_answer
    from backend.long_memory import context

    class Store:
        rows = [measurement("s", 1, 76)]

        def read(self, owner, *, purpose, at, history):
            assert history
            assert owner == "alice" and purpose == "cloud"
            return self.rows

    class Answer:
        async def run(self, prompt, **kwargs):
            assert "76" in prompt and "stale" not in prompt
            Store.rows = []
            return "private draft"

    monkeypatch.setenv("MEMORY_STRATEGY", "B7")
    monkeypatch.setattr(context, "open_store", Store)
    state = dict(
        user_id="alice",
        user_input="体重",
        agent_history=[{"memory_context": "stale"}],
        agents={"answer": Answer()},
    )
    result = asyncio.run(compose_answer(state))
    assert "已变更" in result["assistant_messages"][0]


def test_conflicting_measurements_do_not_pick_a_winner():
    prompt, _ = build_context(
        {"user": "最近体重"}, [measurement("a", 1, 77), measurement("b", 1, 80)]
    )
    assert prompt["measurements"] == []
    assert "冲突" in str(prompt["missing"])
