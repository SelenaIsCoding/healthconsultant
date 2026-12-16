"""Build and execute the LangGraph-based medical consultation workflow."""

import os
from functools import lru_cache
from typing import Any, Dict, List

from langgraph.graph import END, StateGraph

from backend import PROJECT_ROOT
from backend.agents.answer_agent import AnswerBot
from backend.agents.intent_agent import IntentReg
from backend.agents.risk_agent import RiskReg
from backend.agents.search_agent import Searcher
from backend.agents.agent_llm import OpenaiApi as LLMApi
from backend.db_utils import (
    db_load_agent_state,
    db_load_messages,
    db_save_agent_state,
)
from backend.workflow.context_compressor import build_compressed_context
from backend.workflow.memory import update_memory
from backend.workflow.graph_state import MedicalGraphState
from backend.workflow.nodes import (
    clarification_answer,
    compose_answer,
    emergency_answer,
    no_evidence_answer,
    medicine_unconfirmed_answer,
    mental_review_pending_answer,
    parse_input,
    permission_denied_answer,
    post_risk_check,
    pre_risk_check,
    route_after_evidence,
    route_after_input,
    route_after_post_risk,
    route_after_pre_risk,
    route_after_routing,
    route_request,
    task_failure_answer,
    validate_evidence,
)
from backend.core.logging import logger
from backend.workflow.progress import execution_trace, track_node

knowledge_data_path = os.path.join(PROJECT_ROOT, "knowledge")


@lru_cache(maxsize=1)
def init_rag_pipeline():
    from backend.rag.model import SiliconFlowEmbeddings
    from backend.rag.utils import create_rag_pipeline

    logger.info(
        f"[MedicalGraph][init_rag_pipeline] knowledge_data_path={knowledge_data_path} "
        "backend=postgresql+pgvector"
    )
    return create_rag_pipeline(
        embedding_func=SiliconFlowEmbeddings(),
        llm=LLMApi(),
        data_path=knowledge_data_path,
        force_rebuild=False,
        chunk_size=700,
        chunk_overlap=80,
        reranker_model_name=None,
        lightrag_base_url=None,
    )


@lru_cache(maxsize=1)
def init_medical_graph():
    logger.info("[MedicalGraph][init_medical_graph] building LangGraph")
    graph = StateGraph(MedicalGraphState)

    graph.add_node("input_parse", track_node("input_parse", parse_input))
    graph.add_node("pre_risk", track_node("pre_risk", pre_risk_check))
    graph.add_node("route", track_node("route", route_request))
    graph.add_node(
        "evidence_validation", track_node("evidence_validation", validate_evidence)
    )
    graph.add_node("post_risk", track_node("post_risk", post_risk_check))
    graph.add_node("answer", track_node("answer", compose_answer))
    graph.add_node("emergency_answer", track_node("emergency_answer", emergency_answer))
    graph.add_node(
        "clarification_answer", track_node("clarification_answer", clarification_answer)
    )
    graph.add_node(
        "task_failure_answer", track_node("task_failure_answer", task_failure_answer)
    )
    graph.add_node(
        "no_evidence_answer", track_node("no_evidence_answer", no_evidence_answer)
    )
    graph.add_node(
        "medicine_unconfirmed_answer",
        track_node("medicine_unconfirmed_answer", medicine_unconfirmed_answer),
    )
    graph.add_node(
        "mental_review_pending_answer",
        track_node("mental_review_pending_answer", mental_review_pending_answer),
    )
    graph.add_node(
        "permission_denied_answer",
        track_node("permission_denied_answer", permission_denied_answer),
    )
    graph.add_node("update_memory", track_node("update_memory", update_memory))

    from backend.workflow.autonomous import (
        decide_next_action,
        execute_action,
        observe_results,
        route_decision,
        validate_answer,
    )

    from backend.skill_runtime.selector import select_skills

    graph.add_node("select_skills", track_node("select_skills", select_skills))
    graph.add_edge("select_skills", "decide")
    graph.add_node("answer_review", track_node("answer_review", validate_answer))
    graph.add_node("decide", track_node("decide", decide_next_action))
    graph.add_node("execute_action", track_node("execute_action", execute_action))
    graph.add_node("observe", track_node("observe", observe_results))
    graph.add_node("ask_user", lambda state: {})
    graph.add_conditional_edges(
        "decide",
        route_decision,
        {
            "call_skill": "execute_action",
            "call_tool": "execute_action",
            "load_skill": "decide",
            "ask_user": "ask_user",
            "escalate": "emergency_answer",
            "finish": "evidence_validation",
            "stop": "task_failure_answer",
            "emergency": "emergency_answer",
            "medicine_unconfirmed": "medicine_unconfirmed_answer",
            "review_pending": "mental_review_pending_answer",
        },
    )
    graph.add_edge("execute_action", "observe")
    graph.add_conditional_edges(
        "observe",
        lambda state: state["next_action"],
        {
            "decide": "decide",
            "stop": "task_failure_answer",
            "emergency": "emergency_answer",
            "medicine_unconfirmed": "medicine_unconfirmed_answer",
            "review_pending": "mental_review_pending_answer",
        },
    )
    graph.add_edge("ask_user", "update_memory")
    graph.set_entry_point("input_parse")
    graph.add_conditional_edges(
        "input_parse",
        route_after_input,
        {"permission_denied": "permission_denied_answer", "continue": "pre_risk"},
    )
    graph.add_conditional_edges(
        "pre_risk",
        route_after_pre_risk,
        {"emergency": "emergency_answer", "continue": "route"},
    )
    graph.add_conditional_edges(
        "route",
        lambda s: (
            "select_skills"
            if route_after_routing(s) == "continue" and s.get("skill_catalog")
            else route_after_routing(s)
        ),
        {
            "emergency": "emergency_answer",
            "clarification": "clarification_answer",
            "task_failure": "task_failure_answer",
            "continue": "decide",
            "select_skills": "select_skills",
        },
    )
    graph.add_conditional_edges(
        "evidence_validation",
        route_after_evidence,
        {"no_evidence": "no_evidence_answer", "continue": "post_risk"},
    )
    graph.add_conditional_edges(
        "post_risk",
        route_after_post_risk,
        {"emergency": "emergency_answer", "continue": "answer"},
    )
    graph.add_edge("answer", "answer_review")
    graph.add_edge("answer_review", "update_memory")
    graph.add_edge("emergency_answer", "update_memory")
    graph.add_edge("clarification_answer", "update_memory")
    graph.add_edge("task_failure_answer", "update_memory")
    graph.add_edge("no_evidence_answer", "update_memory")
    graph.add_edge("medicine_unconfirmed_answer", "update_memory")
    graph.add_edge("mental_review_pending_answer", "update_memory")
    graph.add_edge("permission_denied_answer", "update_memory")
    graph.add_edge("update_memory", END)

    compiled_graph = graph.compile()
    logger.info("[MedicalGraph][init_medical_graph] graph compiled")
    return compiled_graph


def retained_history(messages):
    """Never replay attachment-derived turns into a later provider request."""
    retained = []
    sensitive = False
    for m in messages:
        meta = m.get("metadata") or {}
        if m["role"] == "user":
            sensitive = bool(meta.get("file_ids"))
        if meta.get("reset_context"):
            retained = []
        elif not sensitive:
            retained.append(m)
    return retained


def prepare_api_graph_state(
    user_id: str,
    conversation_id: str,
    messages: List[Dict[str, Any]],
    defer=False,
) -> Dict[str, Any]:
    from backend.long_memory.context import enabled

    # Legacy summaries do not track source dependencies for revocation.
    if enabled():
        return {
            "compression": {},
            "agent_history": [],
            "scene_label": "",
            "scene_attribute": {},
            "extra_query": [],
            "search_results": {},
            "filter_weblist": [],
        }
    agent_state = db_load_agent_state(user_id, conversation_id)
    if defer:
        messages = retained_history(messages)
    compression_result = build_compressed_context(
        user_id=user_id,
        conversation_id=conversation_id,
        messages=messages,
        agent_state=agent_state,
    )
    if not defer:
        db_save_agent_state(
            user_id=user_id,
            conversation_id=conversation_id,
            metadata=compression_result.metadata,
        )

    return {
        "compression": compression_result.metadata,
        "agent_history": compression_result.history,
        "scene_label": agent_state.get("scene_label", ""),
        "scene_attribute": agent_state.get("scene_attr", {}) or {},
        "extra_query": [],
        "search_results": {},
        "filter_weblist": [],
    }


def save_api_agent_state(
    user_id: str,
    conversation_id: str,
    result: MedicalGraphState,
    should_reset_context: bool,
) -> None:
    if should_reset_context:
        db_save_agent_state(
            user_id=user_id,
            conversation_id=conversation_id,
            agent_history=[],
            scene_label="",
            scene_attr={},
            last_web_results={},
        )
        return

    db_save_agent_state(
        user_id=user_id,
        conversation_id=conversation_id,
        agent_history=result.get("agent_history", []),
        scene_label=result.get("scene_label", ""),
        scene_attr=result.get("scene_attribute", {}) or {},
        last_web_results=result.get("search_results", {}) or {},
    )


async def generate_answer_with_medical_graph(
    user_id: str,
    conversation_id: str,
    content: str,
    attachments: List[Dict[str, Any]] = None,
    include_metadata: bool = False,
    defer=False,
    skill_context=None,
    photo_descriptions=None,
    package_labels=None,
) -> Any:
    messages = db_load_messages(user_id, conversation_id)
    prepared_state = (
        prepare_api_graph_state(user_id, conversation_id, messages, True)
        if defer
        else prepare_api_graph_state(user_id, conversation_id, messages)
    )
    graph = init_medical_graph()
    from backend.agents.vision import PhotoTurnApi

    photo_llm = PhotoTurnApi() if photo_descriptions else None
    agents = {
        **({"photo_llm": photo_llm} if photo_llm else {}),
        "intent": IntentReg(photo_llm) if photo_llm else IntentReg(),
        "answer": AnswerBot(photo_llm) if photo_llm else AnswerBot(),
        "search": Searcher(),
        "risk": RiskReg(photo_llm) if photo_llm else RiskReg(),
    }
    initial_state: MedicalGraphState = {
        "user_id": user_id,
        "conversation_id": conversation_id,
        **(skill_context or {}),
        "user_input": content,
        "agent_history": prepared_state["agent_history"],
        "agents": agents,
        "rag_pipeline": (
            init_rag_pipeline().for_user(user_id)
            if os.getenv("KNOWLEDGE_ENABLED", "false").lower() == "true"
            else init_rag_pipeline()
        ),
        "search_enabled": os.getenv("WEB_SEARCH_ENABLED", "true").lower() == "true",
        "attachments": attachments or [],
        "photo_descriptions": photo_descriptions or [],
        "package_labels": package_labels or {},
        "scene_label": prepared_state["scene_label"],
        "scene_attribute": prepared_state["scene_attribute"],
        "extra_query": prepared_state["extra_query"],
        "search_results": prepared_state["search_results"],
        "filter_weblist": prepared_state["filter_weblist"],
    }

    trace = []
    from backend.workflow.progress import sequence
    from backend.skill_runtime.state import skill_outcome
    from itertools import count

    counter_token = sequence.set(count(1))
    trace_token = execution_trace.set(trace)
    try:
        result = await graph.ainvoke(initial_state, config={"recursion_limit": 50})
    finally:
        execution_trace.reset(trace_token)
        sequence.reset(counter_token)
    assistant_messages = list(result.get("assistant_messages", []))
    if result.get("warning") and not assistant_messages:
        assistant_messages.append(result["warning"])
    if not defer:
        save_api_agent_state(
            user_id=user_id,
            conversation_id=conversation_id,
            result=result,
            should_reset_context=bool(result.get("should_reset_context")),
        )
    logger.info(
        f"[MedicalGraph][api] graph_done user_id={user_id} conversation_id={conversation_id} "
        f"assistant_messages={len(assistant_messages)}"
    )
    if include_metadata:
        return {
            **(
                {
                    "turn_state": (
                        {}
                        if result.get("should_reset_context")
                        or attachments
                        or photo_descriptions
                        or package_labels
                        or result.get("skill_run", {}).get("plan")
                        else {
                            **{
                                k: result[k]
                                for k in (
                                    "agent_history",
                                    "scene_label",
                                    "scene_attribute",
                                    "search_results",
                                )
                                if k in result
                            },
                            "compression": prepared_state["compression"],
                        }
                    )
                }
                if defer
                else {}
            ),
            **(skill_outcome(result) if skill_context else {}),
            "messages": assistant_messages,
            "execution_steps": trace,
            "sources": [
                {
                    "evidence_id": item.evidence_id,
                    "source": item.source.value,
                    "title": item.title,
                    "url": str(item.url) if item.url else None,
                    "locator": item.locator,
                    "chunk_id": item.metadata.get("chunk_id"),
                    "revision_id": item.metadata.get("revision_id"),
                    "claim_id": item.metadata.get("claim_id"),
                    "version_id": item.metadata.get("source_version_id"),
                    "excerpt": item.excerpt,
                }
                for item in result.get("evidences", [])
            ],
            "response_status": "completed",
            "requires_emergency": result.get("branch_reason")
            in {"emergency_risk", "mental_health_crisis"},
            "risk_level": (result.get("risk") or {}).get("risk_level", "low"),
        }
    return assistant_messages
