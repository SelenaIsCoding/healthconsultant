"""Minimal RAG-to-clinical DAG wiring."""

from typing import Any, Dict

from backend.schemas import TaskLabel, TaskSpec

from .clinical import ClinicalReasoningSkill, RAGRetrievalSkill
from .dag import DAGRunResult, DAGTask, TaskDAGScheduler
from .executor import ExecutionPolicy, SkillExecutor
from .registry import SkillRegistry
from .report_reader import ReportReaderSkill


async def run_minimal_clinical_pipeline(
    user_input: str,
    rag_pipeline: Any,
    answer_agent: Any,
    metadata: Dict[str, Any] = None,
    policy: ExecutionPolicy = None,
) -> DAGRunResult:
    skills = [RAGRetrievalSkill(rag_pipeline), ClinicalReasoningSkill(answer_agent)]
    attachments = (metadata or {}).get("attachments", [])
    if attachments:
        skills.append(ReportReaderSkill())
    registry = SkillRegistry(skills)
    executor = SkillExecutor(registry, policy or ExecutionPolicy())
    tasks = [
        DAGTask(
            TaskSpec(
                task_id="retrieve_context",
                label=TaskLabel.MEDICAL_QA,
                instruction="Retrieve relevant medical knowledge",
            ),
            RAGRetrievalSkill.name,
        )
    ]
    clinical_dependencies = ["retrieve_context"]
    if attachments:
        tasks.append(
            DAGTask(
                TaskSpec(
                    task_id="read_report",
                    label=TaskLabel.REPORT_INTERPRETATION,
                    instruction="Extract and conservatively interpret report fields",
                    attachment_ids=[
                        item.get("file_id", "")
                        for item in attachments
                        if item.get("file_id")
                    ],
                ),
                ReportReaderSkill.name,
            )
        )
        clinical_dependencies.append("read_report")
    tasks.append(
        DAGTask(
            TaskSpec(
                task_id="clinical_answer",
                label=TaskLabel.MEDICAL_QA,
                instruction="Generate a grounded health consultation answer",
                depends_on=clinical_dependencies,
            ),
            ClinicalReasoningSkill.name,
            allow_failed_dependencies=True,
        )
    )
    return await TaskDAGScheduler(executor).run(tasks, user_input, metadata)
