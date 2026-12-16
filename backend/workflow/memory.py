"""Load and update consultation memory."""

import json
from typing import Any, Dict, List

from backend.long_memory.context import enabled
from backend.agents.agent_llm import OpenaiApi as LLMApi
from backend.db_utils import (
    db_deactivate_memory,
    db_search_memories,
    db_upsert_memory,
    format_memories_for_prompt,
)
from backend.workflow.graph_state import MedicalGraphState
from backend.core.logging import logger


def agent_content(result: Any) -> str:
    return getattr(result, "content", result)


def graph_ctx(state: MedicalGraphState) -> str:
    return (
        f"user_id={state.get('user_id', '')} "
        f"conversation_id={state.get('conversation_id', '')} "
        f"history_len={len(state.get('agent_history', []))}"
    )


def log_node_start(node: str, state: MedicalGraphState, extra: str = "") -> None:
    logger.info(
        f"[MedicalGraph][{node}] start {graph_ctx(state)} "
        f"input_length={len(str(state.get('user_input', '')))} {extra}".strip()
    )


def log_node_end(node: str, state: MedicalGraphState, extra: str = "") -> None:
    logger.info(f"[MedicalGraph][{node}] end {graph_ctx(state)} {extra}".strip())


def log_route(node: str, route: str, state: MedicalGraphState, extra: str = "") -> str:
    logger.info(
        f"[MedicalGraph][{node}] route={route} {graph_ctx(state)} {extra}".strip()
    )
    return route


def log_agent_io(
    agent_name: str, node: str, input_data: Any = None, output_data: Any = None
) -> None:
    agent_logger = logger.bind(agent_io=True)
    if input_data is not None:
        agent_logger.info(f"[{agent_name}] 输入:\n{input_data}")
    if output_data is not None:
        agent_logger.info(f"[{agent_name}] 输出:\n{output_data}")


def remove_memory_context(agent_history: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [item for item in agent_history if "memory_context" not in item]


def parse_json_object_or_list(text: str, default: Any) -> Any:
    cleaned = (
        (text or "")
        .replace("```json", "")
        .replace("```", "")
        .replace("“", '"')
        .replace("”", '"')
    ).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        return default


async def load_memory(state: MedicalGraphState) -> MedicalGraphState:
    if enabled():
        return {"agent_history": [], "memories": [], "memory_context": ""}
    log_node_start("load_memory", state)
    user_id = state.get("user_id", "")
    if not user_id:
        logger.warning(
            "[MedicalGraph][load_memory] missing user_id, skip memory lookup"
        )
        return {"memories": [], "memory_context": ""}

    memories = db_search_memories(
        user_id=user_id,
        query=state.get("user_input", ""),
        limit=8,
        conversation_id=state.get("conversation_id", ""),
    )
    memory_context = format_memories_for_prompt(memories)

    agent_history = remove_memory_context(state.get("agent_history", []))
    if memory_context:
        agent_history.insert(0, {"memory_context": memory_context})

    log_node_end(
        "load_memory",
        state,
        extra=f"memories={len(memories)} memory_context_len={len(memory_context)}",
    )
    return {
        "agent_history": agent_history,
        "memories": memories,
        "memory_context": memory_context,
    }


async def update_memory(state: MedicalGraphState) -> MedicalGraphState:
    if enabled():
        return {}
    log_node_start("update_memory", state)
    user_id = state.get("user_id", "")
    user_input = state.get("user_input", "")
    assistant_messages = state.get("assistant_messages", [])
    if not user_id or not user_input:
        logger.warning(
            "[MedicalGraph][update_memory] missing user_id or user_input, skip"
        )
        return {}

    if state.get("attachments") or any(
        e.source.value == "knowledge_base" for e in state.get("evidences", [])
    ):
        return {}
    if state.get("skill_catalog"):
        return {}
    explicit_memory = extract_explicit_memory(user_input)
    if explicit_memory:
        logger.info("[MedicalGraph][update_memory] explicit_memory=True")
        db_upsert_memory(
            user_id=user_id,
            content=explicit_memory[:240],
            category="context",
            source="user_explicit",
            importance=5,
            tags=["explicit"],
        )

    forget_keyword = extract_forget_keyword(user_input)
    if forget_keyword:
        deactivated_count = 0
        for memory in db_search_memories(user_id, forget_keyword, limit=10):
            if forget_keyword in memory.get("content", ""):
                db_deactivate_memory(user_id, memory["memory_id"])
                deactivated_count += 1
        logger.info(
            f"[MedicalGraph][update_memory] forget_requested=True deactivated={deactivated_count}"
        )

    # Attachment text is transient authorization-scoped data. Never send an upload
    # or an answer derived from it to the automatic long-term-memory extractor.
    if state.get("attachments"):
        log_node_end(
            "update_memory", state, extra="attachments_present skip_auto_extract"
        )
        return {}
    if state.get("branch_reason"):
        log_node_end(
            "update_memory",
            state,
            extra=f"branch={state.get('branch_reason')} skip_auto_extract",
        )
        return {}

    assistant_text = "\n".join(assistant_messages)
    if not assistant_text:
        log_node_end(
            "update_memory", state, extra="assistant_messages=0 skip_auto_extract"
        )
        return {}

    existing_memories = format_memories_for_prompt(
        db_search_memories(user_id, user_input, limit=12)
    )
    prompt = f"""
你是健康咨询应用的长期记忆整理模块，风格参考 Claude Code 的持久记忆：
- 最多保存 3 条未来回答会长期有用的最小事实、偏好、约束或长期健康背景。
- 不保存一次性的临时症状，除非用户明确说“记住”或它是长期病史/过敏/用药/偏好。
- 不保存检查报告原文、OCR 文本、逐项指标、附件内容或可从附件还原的信息。
- 不保存敏感身份证件、银行卡、密码等信息。
- 如果已有记忆表达了同一件事，可以返回更新后的更准确版本。
- 只返回 JSON 数组，不要返回其他文字。

可用 category: profile, preference, medical, constraint
importance: 1 到 5

已有记忆：
{existing_memories}

本轮用户输入：
{user_input}

本轮助手回复：
{assistant_text}

输出格式：
[
  {{"content": "一条简洁、可长期复用的记忆", "category": "medical", "importance": 4, "tags": ["标签"]}}
]
如果没有值得保存的记忆，返回 []。
"""
    try:
        log_agent_io("LLMApi", "update_memory", input_data=prompt)
        rsp = await LLMApi()._aask(prompt=prompt, temperature=0.2)
        log_agent_io("LLMApi", "update_memory", output_data=rsp)
        candidates = parse_json_object_or_list(rsp, [])
        if not isinstance(candidates, list):
            logger.warning(
                "[MedicalGraph][update_memory] extractor returned non-list JSON"
            )
            return {}

        saved_count = 0
        for candidate in candidates[:3]:
            if not isinstance(candidate, dict):
                continue
            content = str(candidate.get("content", "")).strip()
            if not content:
                continue
            db_upsert_memory(
                user_id=user_id,
                content=content[:240],
                category=(
                    candidate.get("category")
                    if candidate.get("category")
                    in {"profile", "preference", "medical", "constraint"}
                    else "context"
                ),
                source="auto_extracted",
                importance=int(candidate.get("importance", 3) or 3),
                tags=candidate.get("tags", []),
                metadata={
                    "scene_label": state.get("scene_label", ""),
                    "risk": state.get("risk", {}),
                },
            )
            saved_count += 1
        log_node_end(
            "update_memory",
            state,
            extra=f"candidates={len(candidates)} saved={saved_count}",
        )
    except Exception:
        logger.warning("[MedicalGraph][update_memory] failed, skipped")

    return {}


def extract_explicit_memory(user_input: str) -> str:
    for marker in ("请记住", "记住", "帮我记住"):
        if marker in user_input:
            return user_input.split(marker, 1)[-1].strip(" ：:，,。 ")
    return ""


def extract_forget_keyword(user_input: str) -> str:
    for marker in ("忘记", "不要记住", "删除记忆"):
        if marker in user_input:
            return user_input.split(marker, 1)[-1].strip(" ：:，,。 ")
    return ""
