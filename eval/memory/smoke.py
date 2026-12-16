import json
from pathlib import Path

cases = json.loads(Path(__file__).with_name("questions.json").read_text(encoding="utf8"))


def run_case(case):
    from datetime import datetime
    from backend.db_utils import ensure_user
    from backend.long_memory.context import build_context, recall
    from backend.long_memory.store import MemoryStore

    owner = case.get("owner", "reader")
    ensure_user("reader")
    ensure_user("other")
    store = MemoryStore()
    for i, value in enumerate(case["values"]):
        measurement = {}
        if "dates" in case:
            measurement = dict(
                kind="health",
                observed_at=datetime.fromisoformat(case["dates"][i] + "T00:00:00+00:00"),
                unit="kg",
            )
        result = store.mutate(
            owner,
            request_id=str(i),
            action="ADD",
            expected_generation=i,
            predicate=case["predicate"],
            value=value,
            confirmed=case.get("confirmed", True),
            cloud=case.get("cloud", True),
            **measurement,
        )
    if "action" in case:
        store.mutate(
            owner,
            request_id="change",
            action=case["action"],
            fact_id=result["fact_id"],
            version_id=result["version_id"],
            expected_generation=len(case["values"]),
            value=case.get("replacement"),
            confirmed=True,
            cloud=True,
        )
    rows = recall("reader", case["question"])
    prompt, _ = build_context({"user": case["question"]}, rows)
    return [row["value"] for row in prompt["personal"] + prompt["measurements"]]
