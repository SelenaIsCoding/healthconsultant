import asyncio
from types import SimpleNamespace

from backend.schemas import TaskLabel
from backend.skills.package_label import package_candidates
from backend.workflow.autonomous import (
    decide_next_action,
    execute_action,
    observe_results,
)
from backend.workflow.nodes import medicine_unconfirmed_answer, route_after_routing

QUESTION = "请帮我识别这个药品并说明注意事项："


def test_label_uses_only_ready_non_report_images():
    image = dict(
        file_id="a",
        status="ready",
        mime_type="image/png",
        metadata={"ocr": {"text": "999\n感冒灵颗粒\n10克"}},
    )
    assert package_candidates(QUESTION, [image]) == {"a": ["感冒灵颗粒"]}
    assert not package_candidates("帮我描述颜色", [image])
    assert not package_candidates(QUESTION, [dict(image, status="pending")])
    image["metadata"]["report"] = {"metrics": [1]}
    assert not package_candidates(QUESTION, [image])


def test_photo_medicine_flow(monkeypatch):
    monkeypatch.delenv("NMPA_DRUG_API_URL", raising=False)
    route = SimpleNamespace(
        primary_label=TaskLabel.GENERAL_CHAT,
        needs_clarification=True,
        risk_level=SimpleNamespace(value="low"),
    )
    state = dict(
        user_input=QUESTION,
        package_labels={"a": ["感冒灵颗粒"]},
        route_result=route,
        rag_pipeline=None,
    )
    assert route_after_routing(state) == "continue"
    state.update(asyncio.run(decide_next_action(state)))
    state.update(asyncio.run(execute_action(state)))
    assert asyncio.run(observe_results(state))["next_action"] == "medicine_unconfirmed"
    answer = asyncio.run(medicine_unconfirmed_answer(state))["assistant_messages"][0]
    assert "感冒灵颗粒" in answer and "尚未核实" in answer
    route.risk_level.value = "high"
    assert route_after_routing(state) == "emergency"
