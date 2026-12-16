"""Tests for skill registration, execution, retries, and DAG scheduling."""

import asyncio
from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from backend.skills import (
    DAGTask,
    ExecutionPolicy,
    InvalidTaskDAG,
    Skill,
    SkillExecutor,
    SkillRegistry,
    TaskDAGScheduler,
    run_minimal_clinical_pipeline,
)
from backend.schemas import TaskSpec, TaskStatus


class FunctionSkill(Skill):
    def __init__(self, name, function):
        self.name = name
        self.function = function

    async def run(self, context):
        return await self.function(context)


def task(task_id, skill_name, depends_on=None, allow_failed=False):
    return DAGTask(
        TaskSpec(
            task_id=task_id,
            label="medical_qa",
            instruction=task_id,
            depends_on=depends_on or [],
        ),
        skill_name,
        allow_failed_dependencies=allow_failed,
    )


def test_dag_rejects_missing_dependency_and_cycles():
    registry = SkillRegistry()
    scheduler = TaskDAGScheduler(SkillExecutor(registry))
    with pytest.raises(InvalidTaskDAG, match="unknown dependencies"):
        scheduler.validate([task("a", "noop", ["missing"])])
    with pytest.raises(InvalidTaskDAG, match="cycle"):
        scheduler.validate([task("a", "noop", ["b"]), task("b", "noop", ["a"])])


def test_scheduler_runs_ready_tasks_in_parallel_and_records_statuses():
    asyncio.run(_test_scheduler_runs_ready_tasks_in_parallel_and_records_statuses())


async def _test_scheduler_runs_ready_tasks_in_parallel_and_records_statuses():
    running = 0
    peak = 0

    async def work(context):
        nonlocal running, peak
        running += 1
        peak = max(peak, running)
        await asyncio.sleep(0.01)
        running -= 1
        return context.task.task_id

    registry = SkillRegistry([FunctionSkill("work", work)])
    result = await TaskDAGScheduler(SkillExecutor(registry)).run(
        [task("a", "work"), task("b", "work")], "query"
    )

    assert peak == 2
    assert result.succeeded
    assert [transition.status for transition in result.transitions].count(
        TaskStatus.RUNNING
    ) == 2


def test_timeout_retries_then_returns_stable_error():
    asyncio.run(_test_timeout_retries_then_returns_stable_error())


async def _test_timeout_retries_then_returns_stable_error():
    attempts = 0

    async def slow(_context):
        nonlocal attempts
        attempts += 1
        await asyncio.sleep(0.05)

    executor = SkillExecutor(
        SkillRegistry([FunctionSkill("slow", slow)]),
        ExecutionPolicy(timeout_seconds=0.005, max_attempts=2, retry_delay_seconds=0),
    )
    result = await TaskDAGScheduler(executor).run([task("a", "slow")], "query")

    assert attempts == 2
    assert result.results["a"].error.code == "SKILL_TIMEOUT"
    assert result.results["a"].error.details["attempts"] == 2


def test_independent_branch_survives_failure_and_dependency_is_degraded():
    asyncio.run(_test_independent_branch_survives_failure_and_dependency_is_degraded())


async def _test_independent_branch_survives_failure_and_dependency_is_degraded():
    async def fail(_context):
        raise RuntimeError("boom")

    async def ok(context):
        return sorted(context.dependency_results)

    registry = SkillRegistry([FunctionSkill("fail", fail), FunctionSkill("ok", ok)])
    result = await TaskDAGScheduler(SkillExecutor(registry)).run(
        [
            task("failed", "fail"),
            task("independent", "ok"),
            task("skipped", "ok", ["failed"]),
            task("degraded", "ok", ["failed"], allow_failed=True),
        ],
        "query",
    )

    assert result.results["failed"].status == TaskStatus.FAILED
    assert result.results["independent"].status == TaskStatus.SUCCEEDED
    assert result.results["skipped"].status == TaskStatus.SKIPPED
    assert result.results["degraded"].status == TaskStatus.SUCCEEDED
    assert result.partial


@dataclass
class FakeRAG:
    should_fail: bool = False

    async def run(self, **_kwargs):
        if self.should_fail:
            raise RuntimeError("rag offline")
        doc = SimpleNamespace(
            doc_id="d1",
            content="多饮可能需要评估血糖。",
            source="vector",
            title="指南",
            score=0.9,
            rerank_score=None,
        )
        return SimpleNamespace(
            queries=["口渴"],
            final_docs=[doc],
            rag_context="多饮可能需要评估血糖。",
        )


class FakeAnswer:
    async def run(self, instruction, **_kwargs):
        return (
            "建议记录饮水量并就医评估。"
            if "rag_context" in instruction
            else "建议就医评估。"
        )


def test_minimal_rag_to_clinical_end_to_end_and_rag_degradation():
    asyncio.run(_test_minimal_rag_to_clinical_end_to_end_and_rag_degradation())


async def _test_minimal_rag_to_clinical_end_to_end_and_rag_degradation():
    success = await run_minimal_clinical_pipeline("总是口渴", FakeRAG(), FakeAnswer())
    degraded = await run_minimal_clinical_pipeline(
        "总是口渴",
        FakeRAG(should_fail=True),
        FakeAnswer(),
        policy=ExecutionPolicy(max_attempts=1),
    )

    assert success.results["clinical_answer"].output["answer"].startswith("建议记录")
    assert degraded.results["clinical_answer"].status == TaskStatus.SUCCEEDED
    assert degraded.results["clinical_answer"].output["degraded"] is True
    assert degraded.partial
