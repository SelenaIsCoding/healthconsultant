"""Progressive context compression for medical conversations.

The compressor deliberately starts with deterministic, dependency-free logic. It
keeps the runtime path safe and fast while giving us clear extension points for a
future LLM-backed auto-compact step.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Optional, Tuple

from backend.core.logging import logger

HistoryItem = Dict[str, str]


@dataclass(frozen=True)
class CompressionConfig:
    """Context budget knobs for the four-stage compression pipeline."""

    max_budget_chars: int = 12000
    recent_budget_chars: int = 7000
    stale_window_messages: int = 12
    microcompact_trigger_chars: int = 9000
    autocompact_trigger_chars: int = 14000
    max_summary_chars: int = 2200
    min_recent_messages: int = 8


MEDICAL_KEEP_KEYWORDS = (
    "过敏",
    "药",
    "用药",
    "服用",
    "剂量",
    "病史",
    "慢性",
    "高血压",
    "糖尿病",
    "冠心病",
    "哮喘",
    "怀孕",
    "孕",
    "哺乳",
    "手术",
    "检查",
    "化验",
    "诊断",
    "发热",
    "高热",
    "胸痛",
    "呼吸困难",
    "意识",
    "抽搐",
    "疼痛",
    "出血",
    "症状",
    "持续",
    "加重",
    "记住",
)

LOW_SIGNAL_PREFIXES = (
    "生成的额外查询：",
    "搜索引擎返回的网页为：",
    "判断需要进一步查询的网页为",
    "我暂时无法完成完整 Agent 流程",
)

LOW_SIGNAL_TEXTS = (
    "你好",
    "您好",
    "谢谢",
    "好的",
    "嗯",
    "哦",
    "ok",
    "OK",
)


@dataclass
class CompressionResult:
    history: List[HistoryItem]
    metadata: Dict[str, Any]


def estimate_chars(items: Iterable[HistoryItem]) -> int:
    return sum(len(next(iter(item.values()), "")) for item in items if item)


def message_to_history_item(message: Dict[str, Any]) -> Optional[HistoryItem]:
    role = message.get("role")
    content = str(message.get("content", "") or "").strip()
    if not content:
        return None
    if role == "user":
        return {"user": content}
    if role == "assistant":
        return {"assistant": content}
    return None


def messages_to_agent_history(messages: List[Dict[str, Any]]) -> List[HistoryItem]:
    history: List[HistoryItem] = []
    for message in messages:
        item = message_to_history_item(message)
        if item:
            history.append(item)
    return history


def item_text(item: HistoryItem) -> str:
    return next(iter(item.values()), "") if item else ""


def has_medical_signal(text: str) -> bool:
    return any(keyword in text for keyword in MEDICAL_KEEP_KEYWORDS)


def is_low_signal(item: HistoryItem) -> bool:
    text = item_text(item).strip()
    if not text:
        return True
    if has_medical_signal(text):
        return False
    if any(text.startswith(prefix) for prefix in LOW_SIGNAL_PREFIXES):
        return True
    if len(text) <= 12 and text.strip("。！？!?，, ") in LOW_SIGNAL_TEXTS:
        return True
    return False


def budget_truncation(
    history: List[HistoryItem],
    config: CompressionConfig,
) -> Tuple[List[HistoryItem], List[HistoryItem]]:
    """Keep the newest messages within a coarse character budget."""
    kept: List[HistoryItem] = []
    total = 0
    for item in reversed(history):
        item_len = len(item_text(item))
        if kept and total + item_len > config.recent_budget_chars:
            break
        kept.append(item)
        total += item_len
        if len(kept) >= config.min_recent_messages and total >= config.recent_budget_chars:
            break
    kept.reverse()
    split_at = max(0, len(history) - len(kept))
    return history[:split_at], kept


def stale_snip(items: List[HistoryItem], keep_tail: int) -> Tuple[List[HistoryItem], int]:
    """Drop stale low-signal history while preserving medical facts."""
    if not items:
        return [], 0

    head = items[:-keep_tail] if keep_tail > 0 else items
    tail = items[-keep_tail:] if keep_tail > 0 else []
    snipped = [item for item in head if not is_low_signal(item)]
    removed = len(head) - len(snipped)
    return snipped + tail, removed


def compact_line(item: HistoryItem, max_chars: int = 180) -> str:
    role, text = next(iter(item.items()))
    role_name = "用户" if role == "user" else "助手"
    text = " ".join(str(text).split())
    if len(text) > max_chars:
        text = text[:max_chars].rstrip() + "..."
    return f"- {role_name}: {text}"


def microcompact(items: List[HistoryItem], config: CompressionConfig) -> str:
    """Create a concise deterministic summary for older retained turns."""
    if not items:
        return ""

    medical_lines: List[str] = []
    other_lines: List[str] = []
    for item in items:
        line = compact_line(item)
        if has_medical_signal(item_text(item)):
            medical_lines.append(line)
        else:
            other_lines.append(line)

    sections: List[str] = []
    if medical_lines:
        sections.append("重要医疗相关信息:\n" + "\n".join(medical_lines[:12]))
    if other_lines:
        sections.append("其他历史上下文:\n" + "\n".join(other_lines[-8:]))

    summary = "\n".join(sections).strip()
    if len(summary) > config.max_summary_chars:
        summary = summary[: config.max_summary_chars].rstrip() + "..."
    return summary


def autocompact(
    previous_summary: str,
    micro_summary: str,
    messages: List[Dict[str, Any]],
    config: CompressionConfig,
) -> Tuple[str, str]:
    """Build a full compact summary placeholder without external LLM calls.

    This is intentionally deterministic for the first runnable version. The
    function boundary is where an LLM summarizer can later be plugged in.
    """
    parts = []
    if previous_summary:
        parts.append("既有压缩摘要:\n" + previous_summary.strip())
    if micro_summary:
        parts.append("本次新增压缩摘要:\n" + micro_summary.strip())

    compact_until_message_id = ""
    if messages:
        compact_until_message_id = str(messages[-1].get("message_id", "") or "")

    summary = "\n\n".join(parts).strip()
    if len(summary) > config.max_summary_chars:
        summary = summary[-config.max_summary_chars :].lstrip()
        summary = "..." + summary
    return summary, compact_until_message_id


def build_context_metadata(
    *,
    level: str,
    previous_metadata: Dict[str, Any],
    summary: str,
    compact_until_message_id: str,
    stats: Dict[str, Any],
) -> Dict[str, Any]:
    metadata = dict(previous_metadata or {})
    metadata["context_compression"] = {
        "version": 1,
        "level": level,
        "summary": summary,
        "compact_until_message_id": compact_until_message_id,
        "stats": stats,
    }
    return metadata


def build_compressed_context(
    *,
    user_id: str,
    conversation_id: str,
    messages: List[Dict[str, Any]],
    agent_state: Dict[str, Any],
    config: Optional[CompressionConfig] = None,
) -> CompressionResult:
    """Run budget truncation -> stale snip -> microcompact -> auto-compact."""
    config = config or CompressionConfig()
    full_history = messages_to_agent_history(messages)
    previous_metadata = dict(agent_state.get("metadata") or {})
    previous_compression = previous_metadata.get("context_compression") or {}
    previous_summary = str(previous_compression.get("summary", "") or "").strip()

    original_chars = estimate_chars(full_history)
    older, recent = budget_truncation(full_history, config)
    snipped_older, stale_removed = stale_snip(
        older,
        keep_tail=config.stale_window_messages,
    )

    micro_summary = ""
    auto_summary = previous_summary
    compact_until_message_id = str(previous_compression.get("compact_until_message_id", "") or "")
    level = "budget_truncation"

    if older:
        level = "stale_snip" if stale_removed else "budget_truncation"

    if estimate_chars(snipped_older) >= config.microcompact_trigger_chars or original_chars > config.max_budget_chars:
        micro_summary = microcompact(snipped_older, config)
        if micro_summary:
            level = "microcompact"

    if original_chars >= config.autocompact_trigger_chars and micro_summary:
        auto_summary, compact_until_message_id = autocompact(
            previous_summary=previous_summary,
            micro_summary=micro_summary,
            messages=messages[: max(0, len(messages) - len(recent))],
            config=config,
        )
        level = "auto_compact"

    summary_for_prompt = auto_summary or micro_summary
    compressed_history: List[HistoryItem] = []
    if summary_for_prompt:
        compressed_history.append({"context_summary": summary_for_prompt})
    compressed_history.extend(recent)

    while estimate_chars(compressed_history) > config.max_budget_chars and len(compressed_history) > 1:
        # Keep the summary when present plus the newest turns. This is the final
        # safety valve for unusually large individual messages.
        pop_index = 1 if "context_summary" in compressed_history[0] else 0
        compressed_history.pop(pop_index)
        level = "budget_truncation"

    stats = {
        "user_id": user_id,
        "conversation_id": conversation_id,
        "messages": len(messages),
        "history_items": len(full_history),
        "original_chars": original_chars,
        "older_items": len(older),
        "recent_items": len(recent),
        "stale_removed": stale_removed,
        "final_items": len(compressed_history),
        "final_chars": estimate_chars(compressed_history),
    }
    metadata = build_context_metadata(
        level=level,
        previous_metadata=previous_metadata,
        summary=summary_for_prompt,
        compact_until_message_id=compact_until_message_id,
        stats=stats,
    )

    logger.info(
        "[MedicalGraph][context_compressor] "
        f"level={level} user_id={user_id} conversation_id={conversation_id} "
        f"messages={len(messages)} original_chars={original_chars} "
        f"final_items={len(compressed_history)} final_chars={stats['final_chars']}"
    )
    return CompressionResult(history=compressed_history, metadata=metadata)
