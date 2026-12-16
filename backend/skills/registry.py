"""Skill discovery and registration."""

from typing import Dict, Iterable

from .base import Skill


class SkillRegistry:
    def __init__(self, skills: Iterable[Skill] = ()) -> None:
        self._skills: Dict[str, Skill] = {}
        for skill in skills:
            self.register(skill)

    def register(self, skill: Skill, replace: bool = False) -> Skill:
        name = getattr(skill, "name", "").strip()
        if not name:
            raise ValueError("skill.name must not be empty")
        if name in self._skills and not replace:
            raise ValueError("skill already registered: %s" % name)
        self._skills[name] = skill
        return skill

    def get(self, name: str) -> Skill:
        try:
            return self._skills[name]
        except KeyError as exc:
            raise KeyError("skill is not registered: %s" % name) from exc

    def names(self):
        return tuple(sorted(self._skills))
