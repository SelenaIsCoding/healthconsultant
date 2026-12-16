"""Reusable ReAct-style agent loop with tool execution support."""

import inspect
import json
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Dict, List

from backend.core.logging import logger


ToolFunc = Callable[..., Any | Awaitable[Any]]


@dataclass
class ReActStep:
    thought: str
    action: str
    action_input: Dict[str, Any] = field(default_factory=dict)
    observation: Any = None


class ReActAgent:
    """Reusable ReAct-style base class.

    The base class keeps the "Thought -> Action -> Observation" mechanics in one
    place. Concrete agents can either run a fully dynamic loop with an LLM, or use
    `act` directly in a controlled workflow when the domain needs stricter safety.
    """

    REACT_PROMPT_TEMPLATE = """
# Role
你是一个 ReAct Agent，需要通过 Thought、Action、Observation 逐步解决任务。

# Tools
{tools}

# Rules
- 每一步只能选择一个 Action。
- Action 必须来自工具列表，或者使用 "Final" 结束。
- 你只能返回 JSON，不要返回其他文字。
- 当信息足够时，Action 使用 "Final"，Action Input 中包含字段 "answer"。

# Task
{task}

# Scratchpad
{scratchpad}

# Output Format
{{
  "thought": "你当前的简短推理",
  "action": "工具名或 Final",
  "action_input": {{}}
}}
"""

    def __init__(self) -> None:
        self.tools: Dict[str, ToolFunc] = {}
        self.tool_descriptions: Dict[str, str] = {}
        self.react_steps: List[ReActStep] = []

    def register_tool(
        self,
        name: str,
        func: ToolFunc,
        description: str = "",
    ) -> None:
        if not name:
            raise ValueError("tool name cannot be empty")
        self.tools[name] = func
        self.tool_descriptions[name] = description or func.__doc__ or ""

    def format_tools(self) -> str:
        if not self.tools:
            return "无可用工具"
        lines = []
        for name, description in self.tool_descriptions.items():
            lines.append(f"- {name}: {description}")
        return "\n".join(lines)

    def format_scratchpad(self) -> str:
        if not self.react_steps:
            return "暂无"
        lines = []
        for index, step in enumerate(self.react_steps, start=1):
            observation = self._short_observation(step.observation)
            lines.extend(
                [
                    f"Step {index}",
                    f"Thought: {step.thought}",
                    f"Action: {step.action}",
                    f"Action Input: {json.dumps(step.action_input, ensure_ascii=False)}",
                    f"Observation: {observation}",
                ]
            )
        return "\n".join(lines)

    def export_react_steps(self) -> List[Dict[str, Any]]:
        return [
            {
                "thought": step.thought,
                "action": step.action,
                "action_input": step.action_input,
                "observation": self._short_observation(step.observation),
            }
            for step in self.react_steps
        ]

    async def act(
        self,
        action: str,
        action_input: Dict[str, Any] | None = None,
        thought: str = "",
    ) -> Any:
        action_input = action_input or {}
        if action not in self.tools:
            raise ValueError(f"unknown ReAct tool: {action}")

        tool = self.tools[action]
        logger.info(
            f"[{self.__class__.__name__}][ReAct] action={action} "
            f"input={json.dumps(action_input, ensure_ascii=False)}"
        )
        if inspect.iscoroutinefunction(tool):
            observation = await tool(**action_input)
        else:
            observation = tool(**action_input)

        self.react_steps.append(
            ReActStep(
                thought=thought,
                action=action,
                action_input=action_input,
                observation=observation,
            )
        )
        logger.info(
            f"[{self.__class__.__name__}][ReAct] observation="
            f"{self._short_observation(observation)}"
        )
        return observation

    async def run_react_loop(
        self,
        task: str,
        llm: Any,
        max_steps: int = 6,
        temperature: float = 0.2,
    ) -> Dict[str, Any]:
        """Run a generic LLM-driven ReAct loop.

        Concrete agents can call this when they want the model to decide which
        registered tool to use next. For high-risk domains, agents can instead
        call `act` in a fixed, auditable workflow.
        """
        self.react_steps = []
        for _ in range(max_steps):
            prompt = self.REACT_PROMPT_TEMPLATE.format(
                tools=self.format_tools(),
                task=task,
                scratchpad=self.format_scratchpad(),
            )
            raw = await llm._aask(prompt=prompt, temperature=temperature)
            decision = self._parse_decision(raw)
            thought = str(decision.get("thought", "")).strip()
            action = str(decision.get("action", "")).strip()
            action_input = decision.get("action_input", {}) or {}
            if not isinstance(action_input, dict):
                action_input = {"input": action_input}

            if action == "Final":
                return {
                    "answer": action_input.get("answer", ""),
                    "react_steps": self.export_react_steps(),
                }

            observation = await self.act(action, action_input, thought=thought)
            if action == "Final":
                return {"answer": observation, "react_steps": self.export_react_steps()}

        return {
            "answer": "",
            "react_steps": self.export_react_steps(),
            "warning": "ReAct loop reached max_steps",
        }

    def _parse_decision(self, raw: str) -> Dict[str, Any]:
        cleaned = (
            (raw or "")
            .replace("```json", "")
            .replace("```", "")
            .replace("“", '"')
            .replace("”", '"')
            .replace("，", ",")
            .strip()
        )
        try:
            decision = json.loads(cleaned)
        except Exception as exc:
            logger.warning(f"[{self.__class__.__name__}][ReAct] decision parse failed: {exc}")
            return {"thought": "", "action": "Final", "action_input": {"answer": raw}}
        if not isinstance(decision, dict):
            return {"thought": "", "action": "Final", "action_input": {"answer": raw}}
        return decision

    def _short_observation(self, observation: Any, limit: int = 800) -> str:
        try:
            text = json.dumps(observation, ensure_ascii=False, default=str)
        except Exception:
            text = str(observation)
        text = text.replace("\n", " ").strip()
        if len(text) > limit:
            return text[:limit] + "..."
        return text
