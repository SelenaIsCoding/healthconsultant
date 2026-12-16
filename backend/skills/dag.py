"""Validated asynchronous Task DAG scheduler."""

import asyncio
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Dict, List

from backend.schemas import ErrorDetail, SkillResult, TaskSpec, TaskStatus

from .base import SkillContext
from .executor import SkillExecutor


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class DAGTask:
    spec: TaskSpec
    skill_name: str
    allow_failed_dependencies: bool = False
    query: str | None = None
    skill_id: str | None = None


@dataclass
class TaskTransition:
    task_id: str
    status: TaskStatus
    timestamp: str = field(default_factory=_now)


@dataclass
class DAGRunResult:
    results: Dict[str, SkillResult]
    transitions: List[TaskTransition]

    @property
    def succeeded(self) -> bool:
        return all(
            result.status == TaskStatus.SUCCEEDED for result in self.results.values()
        )

    @property
    def partial(self) -> bool:
        statuses = {result.status for result in self.results.values()}
        return TaskStatus.SUCCEEDED in statuses and bool(
            statuses & {TaskStatus.FAILED, TaskStatus.SKIPPED}
        )


class InvalidTaskDAG(ValueError):
    pass


class TaskDAGScheduler:
    def __init__(self, executor: SkillExecutor, max_concurrency: int = 8) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1")
        self.executor = executor
        self.max_concurrency = max_concurrency

    @staticmethod
    def validate(tasks: List[DAGTask]) -> None:
        task_ids = [task.spec.task_id for task in tasks]
        if len(task_ids) != len(set(task_ids)):
            raise InvalidTaskDAG("task_id values must be unique")
        known = set(task_ids)
        for task in tasks:
            dependencies = task.spec.depends_on
            if len(dependencies) != len(set(dependencies)):
                raise InvalidTaskDAG(
                    "duplicate dependency on task %s" % task.spec.task_id
                )
            missing = set(dependencies) - known
            if missing:
                raise InvalidTaskDAG(
                    "task %s has unknown dependencies: %s"
                    % (task.spec.task_id, ", ".join(sorted(missing)))
                )
            if task.spec.task_id in dependencies:
                raise InvalidTaskDAG(
                    "task cannot depend on itself: %s" % task.spec.task_id
                )

        indegree = {task.spec.task_id: len(task.spec.depends_on) for task in tasks}
        dependents = {task_id: [] for task_id in known}
        for task in tasks:
            for dependency in task.spec.depends_on:
                dependents[dependency].append(task.spec.task_id)
        ready = [task_id for task_id, degree in indegree.items() if degree == 0]
        visited = 0
        while ready:
            task_id = ready.pop()
            visited += 1
            for dependent in dependents[task_id]:
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    ready.append(dependent)
        if visited != len(tasks):
            raise InvalidTaskDAG("task dependencies contain a cycle")

    async def run(
        self, tasks: List[DAGTask], user_input: str, metadata=None
    ) -> DAGRunResult:
        self.validate(tasks)
        by_id = {task.spec.task_id: task for task in tasks}
        pending = set(by_id)
        results: Dict[str, SkillResult] = {}
        transitions = [
            TaskTransition(task_id=task.spec.task_id, status=TaskStatus.PENDING)
            for task in tasks
        ]
        semaphore = asyncio.Semaphore(self.max_concurrency)

        async def execute(task: DAGTask) -> SkillResult:
            transitions.append(TaskTransition(task.spec.task_id, TaskStatus.RUNNING))
            task.spec.status = TaskStatus.RUNNING
            context = SkillContext(
                task=task.spec,
                user_input=task.query if task.query is not None else user_input,
                dependency_results={key: results[key] for key in task.spec.depends_on},
                metadata={**(metadata or {}), "skill_id": task.skill_id},
            )
            async with semaphore:
                result = await self.executor.execute(task.skill_name, context)
            task.spec.status = result.status
            transitions.append(TaskTransition(task.spec.task_id, result.status))
            return result

        while pending:
            ready = [
                by_id[task_id]
                for task_id in by_id
                if task_id in pending
                if all(
                    dependency in results
                    for dependency in by_id[task_id].spec.depends_on
                )
            ]
            for task in ready:
                failed = [
                    dependency
                    for dependency in task.spec.depends_on
                    if results[dependency].status != TaskStatus.SUCCEEDED
                ]
                if failed and not task.allow_failed_dependencies:
                    task.spec.status = TaskStatus.SKIPPED
                    result = SkillResult(
                        task_id=task.spec.task_id,
                        skill_name=task.skill_name,
                        status=TaskStatus.SKIPPED,
                        error=ErrorDetail(
                            code="DEPENDENCY_FAILED",
                            message="required dependency failed",
                            details={"dependencies": failed},
                        ),
                    )
                    results[task.spec.task_id] = result
                    transitions.append(
                        TaskTransition(task.spec.task_id, TaskStatus.SKIPPED)
                    )
                    pending.remove(task.spec.task_id)

            runnable = [task for task in ready if task.spec.task_id in pending]
            if runnable:
                pending_calls = [
                    asyncio.create_task(execute(task)) for task in runnable
                ]
                try:
                    for future in asyncio.as_completed(pending_calls):
                        item = await future
                        if (metadata or {}).get("stop_on_emergency"):
                            from backend.workflow.action_runtime import (
                                safety_result_branch,
                            )

                            if safety_result_branch([item]) == "emergency":
                                return DAGRunResult({item.task_id: item}, transitions)
                    completed = [future.result() for future in pending_calls]
                finally:
                    for future in pending_calls:
                        if not future.done():
                            future.cancel()
                    await asyncio.gather(*pending_calls, return_exceptions=True)
                for task, result in zip(runnable, completed):
                    results[task.spec.task_id] = result
                    pending.remove(task.spec.task_id)

        return DAGRunResult(results=results, transitions=transitions)
