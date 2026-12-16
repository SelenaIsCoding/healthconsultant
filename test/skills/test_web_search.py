"""Web evidence filtering, graceful degradation and local-first answer policy."""

import asyncio
import json

import pytest

from backend.schemas import (
    Evidence,
    EvidenceSource,
    RouterResult,
    SkillResult,
    TaskLabel,
    TaskSpec,
    TaskStatus,
)
from backend.skills import Skill, SkillContext, WebSearchSkill
from backend.skills.web_search import trusted_url
from backend.workflow import nodes


def context():
    return SkillContext(
        task=TaskSpec(task_id="web", label=TaskLabel.MEDICAL_QA, instruction="Search"),
        user_input="Synthetic question",
        metadata={"attachments": [{"text": "private upload"}]},
    )


def test_search_uses_only_question_and_keeps_trusted_deduplicated_results():
    class Client:
        async def search(self, **kwargs):
            assert kwargs["query"] == "健康咨询 检查解读 指南"
            assert kwargs["include_raw_content"]
            assert kwargs["include_answer"] is False
            assert "private upload" not in json.dumps(kwargs)
            return {
                "results": [
                    {
                        "title": "Official",
                        "url": "https://www.nhs.uk/medicines/",
                        "content": "Official summary",
                        "raw_content": "Official full text",
                    },
                    {"url": "https://www.nhs.uk/medicines/", "content": "Duplicate"},
                    {"url": "https://nhs.uk.attacker.example/", "content": "Untrusted"},
                    {"url": "https://example.com/", "content": "Untrusted"},
                    {"url": "https://who.int/", "content": ""},
                ]
            }

    result = asyncio.run(WebSearchSkill(Client()).run(context()))
    assert len(result["results"]) == 1
    assert result["results"][0]["retrieved_at"]


@pytest.mark.parametrize(
    "url",
    [
        "javascript:alert(1)",
        "https://nhs.uk.evil.example",
        "http://nhs.uk",
        "https://user:pass@nhs.uk",
        "https://[broken",
        "https://localhost",
    ],
)
def test_unsafe_or_untrusted_source_is_rejected(url):
    assert not trusted_url(url)


def test_web_failure_does_not_discard_local_evidence(monkeypatch):
    class Local(Skill):
        name = "rag_retrieval"

        async def run(self, context):
            return {
                "documents": [
                    {"content": "Local evidence", "title": "Local label", "score": 0.8}
                ]
            }

    class FailedWeb(Skill):
        name = "web_search"

        async def run(self, context):
            raise TimeoutError("Synthetic search outage")

    monkeypatch.setattr(
        "backend.workflow.action_runtime.RAGRetrievalSkill", lambda pipeline: Local()
    )
    monkeypatch.setattr("backend.workflow.action_runtime.WebSearchSkill", FailedWeb)
    state = {
        "search_enabled": True,
        "user_input": "Synthetic medical question",
        "rag_pipeline": object(),
        "route_result": RouterResult(
            primary_label=TaskLabel.MEDICAL_QA,
            task_labels=[TaskLabel.MEDICAL_QA],
            risk_level="low",
        ),
    }
    state.update(asyncio.run(nodes.plan_tasks(state)))
    state.update(asyncio.run(nodes.execute_skills(state)))
    assert state["task_results"]["search_web"].status == TaskStatus.FAILED
    assert nodes.route_after_skills(state) == "continue"
    evidence = asyncio.run(nodes.validate_evidence(state))["evidences"]
    assert len(evidence) == 1 and evidence[0].source == EvidenceSource.KNOWLEDGE_BASE


def test_local_evidence_is_numbered_before_web_independent_of_completion_order():
    results = {
        "web": SkillResult(
            task_id="web",
            skill_name="web_search",
            status=TaskStatus.SUCCEEDED,
            output={
                "results": [
                    {
                        "title": "Web",
                        "url": "https://www.nhs.uk/",
                        "content": "Contradicting claim",
                    }
                ]
            },
        ),
        "local": SkillResult(
            task_id="local",
            skill_name="rag_retrieval",
            status=TaskStatus.SUCCEEDED,
            output={"documents": [{"title": "Local", "content": "Local claim"}]},
        ),
    }
    evidence = asyncio.run(nodes.validate_evidence({"task_results": results}))[
        "evidences"
    ]
    assert [item.source for item in evidence] == [
        EvidenceSource.KNOWLEDGE_BASE,
        EvidenceSource.WEB,
    ]
    assert [item.evidence_id for item in evidence] == ["E1", "E2"]


def test_answer_receives_explicit_local_first_conflict_policy(monkeypatch):
    from backend.agents.answer_agent import AnswerBot
    import backend.agents.answer_agent as answer_module

    captured = {}

    class LLM:
        async def _aask(self, **kwargs):
            captured["prompt"] = kwargs["prompt"]
            return "Synthetic answer"

    monkeypatch.setattr(answer_module, "LLMApi", LLM)
    state = {
        "user_input": "Synthetic question",
        "agents": {"answer": AnswerBot()},
        "evidences": [
            Evidence(
                evidence_id="E1",
                source=EvidenceSource.KNOWLEDGE_BASE,
                title="Local",
                excerpt="Local claim",
            ),
            Evidence(
                evidence_id="E2",
                source=EvidenceSource.WEB,
                title="Web",
                excerpt="Contradicting web claim",
            ),
        ],
    }
    asyncio.run(nodes.compose_answer(state))
    prompt = captured["prompt"]
    assert "冲突时采用本地知识库" in prompt
    assert "网络内容覆盖本地结论" in prompt
    assert "Local claim" in prompt and "Contradicting web claim" in prompt
    assert "优先以搜索结果为上下文" not in prompt


def test_uncited_or_web_only_draft_cannot_override_local_evidence(monkeypatch):
    from backend.agents.answer_agent import AnswerBot
    import backend.agents.answer_agent as answer_module

    calls = []

    class LLM:
        async def _aask(self, **kwargs):
            calls.append(kwargs)
            return "仅采用网上不同的结论 [E2]"

    monkeypatch.setattr(answer_module, "LLMApi", LLM)
    evidence = [
        {"evidence_id": "E1", "source": "knowledge_base", "excerpt": "Local claim"},
        {"evidence_id": "E2", "source": "web", "excerpt": "Conflicting claim"},
    ]
    answer = asyncio.run(AnswerBot().run(str({"evidence": evidence}), "medical_qa", {}))
    assert len(calls) == 2
    assert "来源引用未通过校验" in answer


def test_weak_local_similarity_does_not_override_web_evidence():
    local = SkillResult(
        task_id="local",
        skill_name="rag_retrieval",
        status=TaskStatus.SUCCEEDED,
        output={
            "documents": [
                {
                    "title": "Unrelated drug",
                    "content": "Different topic",
                    "score": 0.7,
                    "vector_score": 0.1,
                }
            ]
        },
    )
    evidence = asyncio.run(nodes.validate_evidence({"task_results": {"local": local}}))[
        "evidences"
    ]
    assert evidence == []
