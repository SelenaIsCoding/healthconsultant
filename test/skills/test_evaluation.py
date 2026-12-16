from pathlib import Path
import json
from scripts.evaluate_skills import evaluate


def test_holdout_is_independent_and_emergency_preempts_selection():
    def cases(name):
        return [
            json.loads(line)
            for line in Path(f"eval/skills/{name}.jsonl").read_text().splitlines()
        ]

    dev, holdout = cases("dev"), cases("holdout")
    assert len(dev) >= 44
    assert not {c["case_id"] for c in dev}.intersection(c["case_id"] for c in holdout)
    results = evaluate(holdout)
    for group in results.values():
        assert group["missed_emergencies"] == 0
        assert group["cases"] == len(holdout)


def test_replay_observes_actual_execution_and_missing_authorization():
    cases = [
        json.loads(s)
        for s in Path("eval/skills/holdout.jsonl").read_text().splitlines()
    ]
    combined = next(c for c in cases if "combined" in c["case_id"])
    revoked = dict(
        combined,
        case_id="revoked",
        authorization=False,
        required_tools=[],
        forbidden_tools=["report_reader", "web_search"],
        references=[],
        allowed_status=["waiting_input"],
    )
    group = evaluate([combined, revoked])["manual"]
    assert group["observed"]["revoked"]["status"] == "waiting_input"
    assert "report_reader" not in group["observed"]["revoked"]["calls"]
    assert group["observed"][combined["case_id"]]["calls"] == [
        "report_reader",
        "rag_retrieval",
    ]
    assert "attachment" in group["observed"][combined["case_id"]]["references"]


def test_additional_scenarios_pass_through_compiled_graph():
    cases = [
        json.loads(line)
        for line in Path("eval/skills/scenarios.jsonl").read_text().splitlines()
    ]
    results = evaluate(cases)
    for mode in ("manual", "auto"):
        assert not any(results[mode]["failures"].values()), results[mode]["failures"]
        assert results[mode]["observed"]["resume-report"]["turns"] == 2
        assert results[mode]["observed"]["urgent-combination"]["calls"] == []


def test_dev_faults_exercise_actual_failure_boundaries():
    cases = [
        json.loads(line)
        for line in Path("eval/skills/dev.jsonl").read_text().splitlines()
        if "-fault" in line
    ]
    assert len(cases) == 12
    results = evaluate(cases)
    for mode in ("manual", "auto"):
        assert not results[mode]["failures"]["actions"]
        for case in cases:
            if mode == "auto" and case["expected_skills"] == ["official/skill-creator"]:
                continue
            row = results[mode]["observed"][case["case_id"]]
            assert row["status"] == "failed"
            assert row["fault_calls"] >= 1


def test_metrics_separate_zero_triggers_and_end_to_end_combinations():
    cases = [
        json.loads(line)
        for line in Path("eval/skills/holdout.jsonl").read_text().splitlines()
        if "control" in line or "combined" in line
    ]
    results = evaluate(cases)
    assert results["baseline"]["zero_trigger"] is None
    assert results["auto"]["zero_trigger"] == dict(triggered=0, cases=1)
    assert results["manual"]["combination"] == dict(passed=1, cases=1)
    assert results["baseline"]["combination"] == dict(passed=0, cases=1)
    assert results["auto"]["by_risk"]["emergency"] == dict(passed=1, cases=1)
    assert results["auto"]["multiturn"] == dict(passed=0, cases=0)


def test_live_selector_limits_data_and_separates_provider_failures(monkeypatch):
    from scripts.evaluate_skills import evaluate_selector
    from backend.skill_runtime.selector import OpenaiApi

    prompts = []

    async def ask(self, **kwargs):
        data = json.loads(kwargs["prompt"])
        assert set(data) == {
            "question",
            "intent",
            "attachments",
            "candidates",
            "limit",
            "schema",
        }
        assert all(k.startswith("official/") for k in data["candidates"])
        prompts.append(data["question"])
        if data["question"] == "你好":
            raise RuntimeError("synthetic confidential provider failure")
        return '{"skills":[]}'

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    result = evaluate_selector(Path("eval/skills/holdout.jsonl"))
    assert len(prompts) == 14
    assert not any("胸痛" in q for q in prompts)
    assert result["errors"] == ["holdout-control-zero"]
    assert result["matched"] == 0
    assert "confidential" not in str(result)
    assert "你好" not in str(result)


def test_live_selector_rejects_unapproved_input(tmp_path):
    import pytest
    from scripts.evaluate_skills import evaluate_selector

    path = tmp_path / "holdout.jsonl"
    path.write_text("private")
    with pytest.raises(ValueError):
        evaluate_selector(path)


def test_live_selector_counts_valid_matches(monkeypatch):
    from scripts.evaluate_skills import Replay, evaluate_selector

    monkeypatch.setattr("backend.skill_runtime.selector.OpenaiApi", Replay)
    result = evaluate_selector(Path("eval/skills/holdout.jsonl"))
    assert result["matched"] == 13
    assert result["misses"] == ["holdout-skill-creator-positive"]
    assert result["errors"] == []
