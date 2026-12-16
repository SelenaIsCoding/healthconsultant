"""Tests for shared API schemas and medical workflow data contracts."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.schemas import (
    ErrorResponse,
    Evidence,
    FileRecord,
    RouterResult,
    SkillResult,
    TaskSpec,
    validate_attachments,
)


EXAMPLES_PATH = Path(__file__).parents[2] / "backend" / "api" / "schema_examples.json"


def test_documented_examples_match_models():
    examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))

    RouterResult.model_validate(examples["router_result"])
    TaskSpec.model_validate(examples["task_spec"])
    FileRecord.model_validate(examples["file_record"])
    evidence = Evidence.model_validate(examples["evidence"])
    SkillResult.model_validate(examples["skill_result"])
    ErrorResponse.model_validate(examples["error_response"])

    assert evidence.citation == "[E1]"


def test_router_primary_label_must_be_in_task_labels():
    with pytest.raises(ValidationError):
        RouterResult(
            primary_label="medical_qa",
            task_labels=["general_chat"],
            risk_level="low",
        )


def test_file_record_rejects_unsupported_mime_type():
    with pytest.raises(ValidationError):
        FileRecord(
            file_id="file-1",
            name="payload.exe",
            mime_type="application/octet-stream",
            size_bytes=10,
        )


def test_failed_skill_result_requires_error():
    with pytest.raises(ValidationError):
        SkillResult(task_id="task-1", skill_name="demo", status="failed")


def test_attachment_collection_limits_total_size():
    attachments = [
        FileRecord(
            file_id=f"file-{index}",
            name=f"report-{index}.pdf",
            mime_type="application/pdf",
            size_bytes=6 * 1024 * 1024,
        )
        for index in range(5)
    ]

    with pytest.raises(ValueError, match="total attachment size"):
        validate_attachments(attachments)
