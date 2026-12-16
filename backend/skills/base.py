"""Public contracts for pluggable backend skills."""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict

from backend.schemas import SkillResult, TaskSpec


@dataclass
class SkillContext:
    """Input shared by every skill invocation."""

    task: TaskSpec
    user_input: str
    dependency_results: Dict[str, SkillResult] = field(default_factory=dict)
    metadata: Dict[str, Any] = field(default_factory=dict)


class Skill(ABC):
    """A small, async unit of work managed by :class:`SkillExecutor`."""

    name: str

    @abstractmethod
    async def run(self, context: SkillContext) -> Any:
        """Return the skill output or raise an exception."""
