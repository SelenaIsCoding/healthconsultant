"""Shared API and graph data contracts.

The enums in this module are deliberately string enums so model dumps can be
passed directly between FastAPI, LangGraph and JSON clients.
"""

from enum import Enum
from typing import Literal
from uuid import UUID
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, model_validator


MAX_ATTACHMENT_COUNT = 5
MAX_ATTACHMENT_SIZE_BYTES = 10 * 1024 * 1024
MAX_TOTAL_ATTACHMENT_SIZE_BYTES = 25 * 1024 * 1024
ALLOWED_ATTACHMENT_MIME_TYPES = frozenset(
    {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "image/jpeg",
        "image/png",
        "text/plain",
    }
)
CITATION_FORMAT = "[E{number}]"


class StringEnum(str, Enum):
    """Enum whose values remain readable in JSON and logs."""


class TaskLabel(StringEnum):
    SYMPTOM_TRIAGE = "symptom_triage"
    MEDICAL_QA = "medical_qa"
    REPORT_INTERPRETATION = "report_interpretation"
    MEDICATION_GUIDANCE = "medication_guidance"
    LIFESTYLE_GUIDANCE = "lifestyle_guidance"
    MENTAL_SUPPORT = "mental_support"
    FOLLOW_UP = "follow_up"
    GENERAL_CHAT = "general_chat"


class InputType(StringEnum):
    NEW_REQUEST = "new_request"
    CLARIFICATION_RESPONSE = "clarification_response"
    CONTEXT_UPDATE = "context_update"
    NON_MEDICAL = "non_medical"
    UNCLEAR = "unclear"


class RiskLevel(StringEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"


class TaskStatus(StringEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


class FileStatus(StringEnum):
    PENDING = "pending"
    READY = "ready"
    REJECTED = "rejected"
    FAILED = "failed"
    NEEDS_CONFIRMATION = "needs_confirmation"


class EvidenceSource(StringEnum):
    KNOWLEDGE_BASE = "knowledge_base"
    WEB = "web"
    ATTACHMENT = "attachment"
    USER = "user"


class ErrorDetail(BaseModel):
    """Stable error payload shared by API responses and skill results."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(..., min_length=1, examples=["ATTACHMENT_TOO_LARGE"])
    message: str = Field(..., min_length=1)
    retryable: bool = False
    field: Optional[str] = None
    details: Dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(BaseModel):
    """Top-level unified error response."""

    model_config = ConfigDict(extra="forbid")

    error: ErrorDetail
    request_id: Optional[str] = None


class FileRecord(BaseModel):
    model_config = ConfigDict(extra="forbid")

    file_id: str = Field(..., min_length=1)
    name: str = Field(..., min_length=1, max_length=255)
    mime_type: str
    size_bytes: int = Field(..., ge=1, le=MAX_ATTACHMENT_SIZE_BYTES)
    status: FileStatus = FileStatus.PENDING
    sha256: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    storage_uri: Optional[str] = None
    extracted_text: Optional[str] = None
    error: Optional[ErrorDetail] = None

    @model_validator(mode="after")
    def validate_mime_type(self) -> "FileRecord":
        if self.mime_type not in ALLOWED_ATTACHMENT_MIME_TYPES:
            raise ValueError(f"unsupported attachment MIME type: {self.mime_type}")
        return self


def validate_attachments(attachments: List[FileRecord]) -> List[FileRecord]:
    """Validate limits that apply to an attachment collection."""

    if len(attachments) > MAX_ATTACHMENT_COUNT:
        raise ValueError(f"at most {MAX_ATTACHMENT_COUNT} attachments are allowed")
    total_size = sum(attachment.size_bytes for attachment in attachments)
    if total_size > MAX_TOTAL_ATTACHMENT_SIZE_BYTES:
        raise ValueError(
            "total attachment size must not exceed "
            f"{MAX_TOTAL_ATTACHMENT_SIZE_BYTES} bytes"
        )
    return attachments


class TaskSpec(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(..., min_length=1)
    label: TaskLabel
    instruction: str = Field(..., min_length=1)
    depends_on: List[str] = Field(default_factory=list)
    attachment_ids: List[str] = Field(default_factory=list)
    status: TaskStatus = TaskStatus.PENDING


class RouterResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    input_type: InputType = InputType.NEW_REQUEST
    primary_label: TaskLabel
    task_labels: List[TaskLabel] = Field(..., min_length=1)
    risk_level: RiskLevel
    missing_information: List[str] = Field(default_factory=list, max_length=3)
    needs_clarification: bool = False
    clarification_question: Optional[str] = None
    rationale: str = ""

    @model_validator(mode="after")
    def validate_route(self) -> "RouterResult":
        if self.primary_label not in self.task_labels:
            raise ValueError("primary_label must be present in task_labels")
        if self.needs_clarification and not self.missing_information:
            raise ValueError(
                "missing_information is required when needs_clarification is true"
            )
        if self.needs_clarification and not self.clarification_question:
            raise ValueError(
                "clarification_question is required when needs_clarification is true"
            )
        if self.risk_level == RiskLevel.HIGH and self.needs_clarification:
            raise ValueError("high-risk routes must not wait for clarification")
        return self


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    evidence_id: str = Field(..., pattern=r"^E[1-9][0-9]*$")
    source: EvidenceSource
    title: str = Field(..., min_length=1)
    excerpt: str = Field(..., min_length=1)
    locator: Optional[str] = None
    url: Optional[HttpUrl] = None
    file_id: Optional[str] = None
    relevance_score: Optional[float] = Field(default=None, ge=0, le=1)
    metadata: Dict[str, Any] = Field(default_factory=dict)

    @property
    def citation(self) -> str:
        return f"[{self.evidence_id}]"


class SkillResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task_id: str = Field(..., min_length=1)
    skill_name: str = Field(..., min_length=1)
    status: TaskStatus
    output: Optional[Any] = None
    evidence_ids: List[str] = Field(
        default_factory=list,
        description="Evidence IDs cited by output, rendered as [E1], [E2], etc.",
    )
    error: Optional[ErrorDetail] = None

    @model_validator(mode="after")
    def validate_result(self) -> "SkillResult":
        if self.status == TaskStatus.FAILED and self.error is None:
            raise ValueError("error is required when status is failed")
        return self


class AuthPayload(BaseModel):
    username: str = Field(..., min_length=1, max_length=64, pattern=r"^[\w.@+-]+$")
    password: str = Field(default="", max_length=72)
    display_name: str = ""
    email: str = ""


class ConversationPayload(BaseModel):
    title: str = "新对话"


class StrictPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class SkillPreferences(StrictPayload):
    enabled: bool
    allow_auto: bool = False


class RunAction(StrictPayload):
    action: Literal["pause", "resume", "cancel", "check_review"]
    expected_revision: int = Field(ge=0)


class MessagePayload(StrictPayload):
    vision_file_ids: List[str] = Field(default_factory=list, max_length=MAX_ATTACHMENT_COUNT)
    requested_skills: List[str] = Field(default_factory=list, max_length=3)
    skill_run_id: Optional[UUID] = None
    expected_revision: Optional[int] = Field(None, ge=0)
    plan_id: Optional[UUID] = None
    plan_revision: Optional[int] = Field(None, ge=1)
    request_id: Optional[str] = Field(None, min_length=1, max_length=100)
    content: str = Field(..., min_length=1)
    file_ids: List[str] = Field(default_factory=list, max_length=MAX_ATTACHMENT_COUNT)

    @model_validator(mode="after")
    def validate_unique_file_ids(self) -> "MessagePayload":
        if self.plan_revision is not None and not self.plan_id:
            raise ValueError("A plan revision requires a plan ID")
        if len(set(self.requested_skills)) != len(self.requested_skills) or any(
            len(k) > 80 or not k.startswith(("official/", "user/"))
            for k in self.requested_skills
        ):
            raise ValueError("Invalid skill selection")
        if (self.skill_run_id is None) != (self.expected_revision is None) or (
            self.skill_run_id and self.requested_skills
        ):
            raise ValueError("Resume requires a run and revision only")
        if not set(self.vision_file_ids).issubset(self.file_ids):
            raise ValueError("vision_file_ids must be selected attachments")
        if len(set(self.file_ids)) != len(self.file_ids):
            raise ValueError("file_ids must not contain duplicates")
        return self


class FileMetadataPayload(BaseModel):
    name: str = Field(..., min_length=1, max_length=255)
    mime_type: str
    size_bytes: int = Field(..., ge=1, le=MAX_ATTACHMENT_SIZE_BYTES)

    @model_validator(mode="after")
    def validate_mime_type(self) -> "FileMetadataPayload":
        if self.mime_type not in ALLOWED_ATTACHMENT_MIME_TYPES:
            raise ValueError(f"unsupported attachment MIME type: {self.mime_type}")
        return self


class FileConfirmationPayload(BaseModel):
    accepted: bool = True
    corrected_text: Optional[str] = Field(default=None, max_length=200_000)


class MemoryPayload(BaseModel):
    content: str = Field(..., min_length=1)
    category: str = "context"
    importance: int = 5
    tags: List[str] = Field(default_factory=lambda: ["manual"])


class AccessScope(BaseModel):
    """Internal identity resolved from an authenticated session."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    user_id: str = Field(min_length=1)


class RunConfirmation(StrictPayload):
    skill_run_id: Optional[UUID] = None
    skill_revision: Optional[int] = Field(None, ge=1)

    @model_validator(mode="after")
    def paired_run(self):
        if (self.skill_run_id is None) != (self.skill_revision is None):
            raise ValueError("确认任务需同时提供标识和版本")
        return self


class Confirmable(RunConfirmation):
    id: Optional[UUID] = None
    expected_revision: int = Field(default=0, ge=0)
    preview_digest: Optional[str] = None


class PlanItem(StrictPayload):
    title: str = Field(min_length=1, max_length=160)
    status: Literal["completed", "pending"] = "pending"
    depends_on: list[int] = Field(default_factory=list, max_length=30)


class PlanInput(Confirmable):
    goal: str = Field(min_length=1, max_length=300)
    status: Literal["active", "paused", "completed"] = "active"
    items: list[PlanItem] = Field(min_length=1, max_length=30)
    questions: list[str] = Field(default_factory=list, max_length=10)
    cloud: bool = False

    @model_validator(mode="after")
    def dependencies(self):
        for i, item in enumerate(self.items):
            if len(set(item.depends_on)) != len(item.depends_on) or any(
                j < 0 or j >= i for j in item.depends_on
            ):
                raise ValueError("依赖只能指向前面的里程碑")
            if item.status == "completed" and any(
                self.items[j].status != "completed" for j in item.depends_on
            ):
                raise ValueError("请先完成前置项")
            if self.status == "completed" and item.status != "completed":
                raise ValueError("还有待完成的里程碑")
        if any(len(q) > 200 for q in self.questions):
            raise ValueError("待决问题过长")
        return self


class PlanDraft(StrictPayload):
    """Uncommitted suggestion, without identity, revision or consent fields."""

    goal: str = Field(min_length=1, max_length=300)
    items: list[PlanItem] = Field(min_length=1, max_length=30)
    questions: list[str] = Field(default_factory=list, max_length=10)

    @model_validator(mode="after")
    def pending_only(self):
        if any(item.status != "pending" for item in self.items):
            raise ValueError("草稿不能代替用户确认进度")
        PlanInput.model_validate(self.model_dump())
        return self


class FactInput(Confirmable):
    field: Literal["allergy", "history", "preference", "constraint"]
    value: str = Field(min_length=1, max_length=240)
    source_ref: Literal["self"] = "self"


class PrivateDefinition(StrictPayload):
    template: Literal["weekly-review", "checklist"] | None = None
    slug: str = Field(pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$", max_length=64)
    display_name: str = Field(min_length=1, max_length=48)
    description: str = Field(min_length=1, max_length=300)
    input: str = Field(min_length=1, max_length=240)
    output: str = Field(min_length=1, max_length=240)
    stop: str = Field(min_length=1, max_length=240)
    actions: list[Literal["ask", "summarize", "compare", "checklist"]] = Field(
        min_length=1, max_length=8
    )
    tools: list[
        Literal["rag_retrieval", "report_reader", "medicine_reader", "mental_support"]
    ] = Field(default_factory=list, max_length=4)
    children: list[str] = Field(default_factory=list, max_length=3)

    @model_validator(mode="after")
    def safe(self):
        import re

        import unicodedata

        display = unicodedata.normalize("NFKC", self.display_name).strip().casefold()
        if display.startswith(
            ("官方", "official/", "official ", "official-")
        ) or self.slug.startswith("official-"):
            raise ValueError("个人技能不能使用官方前缀")
        if re.search(r"(://|www\.|<script|\x00|\$\()", self.model_dump_json(), re.I):
            raise ValueError("只支持纯文本描述")
        if len(set(self.tools)) != len(self.tools) or len(set(self.children)) != len(
            self.children
        ):
            raise ValueError("重复权限")
        return self


class DraftInput(PrivateDefinition):
    skill_id: Optional[UUID] = None
    expected_revision: int = Field(default=0, ge=0)


class PublishInput(RunConfirmation):
    preview_digest: str
    expected_revision: int = Field(ge=0)


class RollbackInput(PublishInput):
    version: int = Field(ge=1)
