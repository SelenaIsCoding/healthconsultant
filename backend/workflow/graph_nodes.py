"""Compatibility for the legacy risk router."""

from backend.workflow.memory import log_route
from backend.workflow.graph_state import MedicalGraphState


def route_after_risk(state: MedicalGraphState) -> str:
    if state.get("risk", {}).get("risk_level") == "high":
        return log_route("route_after_risk", "high_risk", state)
    route_result = state.get("route_result")
    if route_result and route_result.needs_clarification:
        return log_route("route_after_risk", "need_more_info", state)
    return log_route("route_after_risk", "continue", state)
