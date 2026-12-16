"""Timeout, retry and stable error conversion for skill calls."""

import asyncio
from dataclasses import dataclass
from typing import Tuple, Type

from backend.schemas import ErrorDetail, SkillResult, TaskStatus
from backend.workflow.progress import publish, identify

from .base import SkillContext
from .registry import SkillRegistry


@dataclass(frozen=True)
class ExecutionPolicy:
    timeout_seconds: float = 30.0
    max_attempts: int = 2
    retry_delay_seconds: float = 0.05
    retryable_exceptions: Tuple[Type[BaseException], ...] = (Exception,)

    def __post_init__(self) -> None:
        if self.timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if self.max_attempts < 1:
            raise ValueError("max_attempts must be at least 1")


class SkillExecutor:
    def __init__(
        self, registry: SkillRegistry, policy: ExecutionPolicy = ExecutionPolicy()
    ) -> None:
        self.registry = registry
        self.policy = policy

    async def execute(self, skill_name: str, context: SkillContext) -> SkillResult:
        labels = {
            "rag_retrieval": "检索本地知识库",
            "web_search": "检索官方医疗网页",
            "report_reader": "解析报告",
            "medicine_reader": "核验药品身份",
            "mental_support": "提供心理支持",
        }
        event = {
            "type": "progress",
            "step": "skill:" + context.task.task_id,
            "label": labels.get(skill_name, skill_name),
        }
        identify(event, context.metadata.get("skill_id"))
        publish({**event, "status": "running"})
        result = await self._execute(skill_name, context)
        if result.status != TaskStatus.SUCCEEDED:
            if skill_name == "web_search":
                event["label"] = "网络检索不可用，继续使用本地结果"
            status = "failed"
        else:
            status = "completed"
            if skill_name == "web_search" and not result.output.get("results"):
                event["label"] = "网络检索未找到匹配来源"
        publish({**event, "status": status})
        return result

    async def _execute(self, skill_name: str, context: SkillContext) -> SkillResult:
        try:
            skill = self.registry.get(skill_name)
        except KeyError as exc:
            return self._failure(context, skill_name, "SKILL_NOT_FOUND", exc, False, 0)

        for attempt in range(1, self.policy.max_attempts + 1):
            try:
                output = await asyncio.wait_for(
                    skill.run(context), timeout=self.policy.timeout_seconds
                )
                return SkillResult(
                    task_id=context.task.task_id,
                    skill_name=skill_name,
                    status=TaskStatus.SUCCEEDED,
                    output=output,
                )
            except asyncio.TimeoutError as exc:
                error = exc
                retryable = True
                code = "SKILL_TIMEOUT"
            except (
                Exception
            ) as exc:  # The boundary deliberately normalizes plugin errors.
                error = exc
                retryable = isinstance(exc, self.policy.retryable_exceptions)
                code = "SKILL_EXECUTION_ERROR"

            if retryable and attempt < self.policy.max_attempts:
                await asyncio.sleep(self.policy.retry_delay_seconds)
                continue
            return self._failure(context, skill_name, code, error, retryable, attempt)

        raise AssertionError("unreachable")

    @staticmethod
    def _failure(context, skill_name, code, exc, retryable, attempts):
        return SkillResult(
            task_id=context.task.task_id,
            skill_name=skill_name,
            status=TaskStatus.FAILED,
            error=ErrorDetail(
                code=code,
                message=str(exc) or exc.__class__.__name__,
                retryable=retryable,
                details={
                    "attempts": attempts,
                    "exception_type": exc.__class__.__name__,
                },
            ),
        )
