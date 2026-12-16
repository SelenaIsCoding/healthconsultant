import asyncio
from functools import wraps


def run_async(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return wrapped


from backend.workflow.autonomous import decide_next_action, observe_results
from backend.agents.agent_llm import OpenaiApi


@run_async
async def test_budget_stops_without_model_call():
    result = await decide_next_action({"action_records": [{}] * 5})
    assert result["next_action"] == "stop"
    assert result["branch_reason"] == "action_budget_exhausted"


@run_async
async def test_repeated_action_stops(monkeypatch):
    async def ask(*args, **kwargs):
        return '{"action":"call_skill","skill_name":"rag_retrieval","purpose":"检索","query":"发热"}'

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    result = await decide_next_action(
        {
            "user_input": "发热",
            "action_records": [
                {"skill": "rag_retrieval", "query": "发热", "result": {}}
            ],
        }
    )
    assert result["next_action"] == "stop"


@run_async
async def test_invalid_tool_stops(monkeypatch):
    async def ask(*args, **kwargs):
        return '{"action":"call_skill","skill_name":"shell","purpose":"运行"}'

    monkeypatch.setattr(OpenaiApi, "__init__", lambda self: None)
    monkeypatch.setattr(OpenaiApi, "_aask", ask)
    assert (await decide_next_action({"user_input": "test"}))["next_action"] == "stop"


@run_async
async def test_empty_evidence_returns_to_decision():
    result = await observe_results({"task_results": {}})
    assert result["next_action"] == "decide"
    assert result["evidences"] == []
