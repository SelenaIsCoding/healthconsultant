"""Typed state contract shared by all medical LangGraph workflow nodes."""

from typing import Any, Dict, List, TypedDict

from backend.schemas import (
    ErrorDetail,
    Evidence,
    FileRecord,
    RouterResult,
    SkillResult,
    TaskSpec,
)


class MedicalGraphState(TypedDict, total=False):
    requested_skills: List[str]
    selected_skills: List[str]
    selection_source: str
    selection_error: bool
    skill_question: str
    skill_catalog: Dict[str, Any]
    skill_plan: List[Dict[str, Any]]
    active_step_id: str
    skill_run: Dict[str, Any]
    reviewed_plan: Dict[str, Any]
    budget: int
    decision: Dict[str, Any]
    next_action: str
    action_records: List[Dict[str, Any]]
    user_id: str
    conversation_id: str
    user_input: str
    agent_history: List[Dict[str, Any]]
    agents: Dict[str, Any]
    rag_pipeline: Any
    search_enabled: bool
    transient_attachment_context: List[Dict[str, Any]]
    permission_denied: bool
    branch_reason: str
    pre_risk: Dict[str, Any]
    post_risk: Dict[str, Any]
    task_transitions: List[Any]

    # Unified routing and task execution state.
    attachments: List[FileRecord]
    photo_descriptions: List[Dict[str, str]]
    package_labels: Dict[str, List[str]]
    route_result: RouterResult
    task_plan: List[TaskSpec]
    task_results: Dict[str, SkillResult]
    evidences: List[Evidence]
    errors: List[ErrorDetail]

    # Legacy medical graph fields retained while nodes migrate to the contracts above.
    intent: str
    risk: Dict[str, Any]
    risk_analysis: Dict[str, Any]
    warning: str
    assistant_messages: List[str]
    scene_label: str
    scene_attribute: Dict[str, Any]
    extra_query: List[str]
    search_results: Dict[str, Any]
    filter_weblist: List[int]
    memory_trace: Dict[str, Any]
    memories: List[Dict[str, Any]]
    memory_context: str
    should_reset_context: bool
