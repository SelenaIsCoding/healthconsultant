from datetime import datetime, timezone
import pytest
from backend.db_utils import ensure_user
from backend.long_memory.store import MemoryStore, MemoryConflict, MemoryNotFound


@pytest.fixture
def store(postgres_url):
    ensure_user("a")
    ensure_user("b")
    return MemoryStore()


def test_replay_is_scoped(store):
    data = dict(
        request_id="r", action="ADD", predicate="language", value="zh", confirmed=True
    )
    result = store.mutate("a", **data)
    assert store.mutate("a", **data) == result
    assert [x["value"] for x in store.read("a")] == ["zh"]
    assert store.read("b") == []
    with pytest.raises(MemoryConflict):
        store.mutate("a", **dict(data, value="en"))
    with pytest.raises(MemoryNotFound):
        store.mutate(
            "b",
            request_id="d",
            action="DELETE",
            fact_id=result["fact_id"],
            expected_generation=1,
        )


def test_measurements(store):
    def day(m):
        return datetime(2025, m, 1, tzinfo=timezone.utc)

    for i, m in enumerate([2, 3, 1]):
        result = store.mutate(
            "a",
            request_id=str(m),
            action="ADD",
            predicate="weight",
            kind="health",
            value=str([80, 75, 81][i]),
            unit="kg",
            observed_at=day(m),
            confirmed=True,
            expected_generation=i,
        )
        if m == 3:
            target = result
    audit = store.read("a", history=True)[-1]["recorded_at"]
    store.mutate(
        "a",
        request_id="c",
        action="CORRECT",
        fact_id=target["fact_id"],
        version_id=target["version_id"],
        expected_generation=3,
        value="76",
        confirmed=True,
    )
    assert [x["value"] for x in store.read("a", history=True)] == ["76", "80", "81"]
    assert store.read("a", history=True, known_at=audit)[0]["value"] == "75"
    assert store.read("a") == []
    store.delete_source("a", "manual", "3")
    assert store.read("a", history=True, known_at=audit)[0]["value"] == "80"


def test_cleanup_retry_and_revocation(store):
    result = store.mutate(
        "a",
        action="ADD",
        request_id="r",
        predicate="style",
        value="short",
        confirmed=True,
        cloud=True,
    )
    assert store.read("a", purpose="cloud")
    job = store.claim_cleanup()
    store.mutate(
        "a",
        action="REVOKE",
        request_id="x",
        fact_id=result["fact_id"],
        expected_generation=1,
    )
    assert not store.read("a", purpose="cloud")
    assert store.read("a")
    assert not store.finish_cleanup(job)
    current = store.claim_cleanup()
    assert store.finish_cleanup(current, failed=True)
    retry = store.claim_cleanup()
    assert retry["attempts"] == 2
    assert not store.finish_cleanup(current)
    assert store.finish_cleanup(retry)
