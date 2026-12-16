"""Adapters for the existing RAG and clinical answer components."""

from typing import Any, Dict

from backend.schemas import TaskStatus

from .base import Skill, SkillContext


class RAGRetrievalSkill(Skill):
    name = "rag_retrieval"

    def __init__(self, pipeline: Any) -> None:
        self.pipeline = pipeline

    async def run(self, context: SkillContext) -> Dict[str, Any]:
        result = await self.pipeline.run(
            user_query=context.user_input,
            scene_label=context.metadata.get("scene_label", ""),
            scene_attr=context.metadata.get("scene_attribute", {}),
            use_bm25=True,
            use_lightrag=False,
            final_top_n=4,
        )
        return {
            "queries": result.queries,
            "diagnostics_degraded": getattr(result, "diagnostics_degraded", False),
            "rag_context": result.rag_context,
            "documents": [
                {
                    "doc_id": doc.doc_id,
                    "chunk_id": doc.doc_id,
                    "document_id": getattr(doc, "document_id", doc.doc_id),
                    "title": doc.title,
                    "source": doc.source,
                    "content": doc.content,
                    "vector_score": getattr(doc, "vector_score", None),
                    "keyword_score": getattr(doc, "keyword_score", None),
                    "fusion_score": getattr(doc, "fusion_score", doc.score),
                    "rerank_score": getattr(doc, "rerank_score", None),
                    "metadata": getattr(doc, "metadata", {}),
                    "score": (
                        doc.rerank_score
                        if getattr(doc, "rerank_score", None) is not None
                        else doc.score
                    ),
                }
                for doc in result.final_docs
            ],
        }


class ClinicalReasoningSkill(Skill):
    name = "clinical_reasoning"

    def __init__(self, answer_agent: Any) -> None:
        self.answer_agent = answer_agent

    async def run(self, context: SkillContext) -> Dict[str, Any]:
        rag_context = ""
        degraded = False
        history = list(context.metadata.get("agent_history", []))
        for result in context.dependency_results.values():
            if result.skill_name == RAGRetrievalSkill.name:
                if result.status == TaskStatus.SUCCEEDED and isinstance(
                    result.output, dict
                ):
                    rag_context = result.output.get("rag_context", "")
                else:
                    degraded = True
            elif result.skill_name == "report_reader":
                if result.status == TaskStatus.SUCCEEDED and isinstance(
                    result.output, dict
                ):
                    history.append(
                        {"structured_reports": result.output.get("reports", [])}
                    )
                else:
                    degraded = True

        if rag_context:
            history.append({"rag_context": rag_context})
        answer = await self.answer_agent.run(
            str(history or [{"user": context.user_input}]),
            scene_label=context.metadata.get("scene_label", "medical_qa"),
            scene_attribute=context.metadata.get("scene_attribute", {}),
            search_results=context.metadata.get("search_results", {}),
        )
        return {"answer": getattr(answer, "content", answer), "degraded": degraded}
