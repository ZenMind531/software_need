"""Wire models for the A knowledge tools and their handoffs."""

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    field_serializer,
    field_validator,
    model_serializer,
    model_validator,
)

Identifier = Annotated[str, Field(min_length=1, max_length=128)]
Text = Annotated[str, Field(min_length=1)]
Count = Annotated[int, Field(ge=0)]
Step = Literal["ingest", "index", "retrieve", "extract", "analyze", "plan", "review", "verify"]


def _check_date(value: str) -> str:
    # Also reject impossible dates while preserving the original offset and precision.
    datetime.fromisoformat(value.upper())
    return value


Timestamp = Annotated[
    str,
    Field(pattern=r"^\d{4}-\d\d-\d\d[Tt]\d\d:\d\d:\d\d(\.\d+)?([Zz]|[+-]([01]\d|2[0-3]):[0-5]\d)$"),
    AfterValidator(_check_date),
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    @field_validator("*", mode="before")
    @classmethod
    def reject_null(cls, value):
        if value is None:
            raise ValueError("可选字段请省略，不传 null")
        return value

    @model_serializer(mode="wrap")
    def omit_unset_nulls(self, handler):
        return {key: value for key, value in handler(self).items() if value is not None}

    def to_dict(self) -> dict:
        return self.model_dump(mode="json", exclude_none=True)


class Error(Contract):
    code: Text
    message: Text
    request_id: Identifier
    field: Text | None = None
    retryable: bool | None = None


class Source(Contract):
    source_id: Identifier
    kind: Literal["brief", "interview", "sheet", "image", "log", "other"]
    title: Text
    locator: Text
    version: Identifier
    owner: Text
    permission: Text
    recorded_at: Timestamp
    simulated: bool
    text: Text | None = None
    file_id: Identifier | None = None
    basis: Text | None = None

    @model_validator(mode="after")
    def check_content(self) -> Self:
        if self.text is None and self.file_id is None:
            raise ValueError("资料须提供 text 或 file_id")
        return self


class IndexRequest(Contract):
    task_id: Identifier
    sources: list[Source] = Field(min_length=1)
    withdraw_ids: list[Identifier] | None = None


class IndexResult(Contract):
    index_id: Identifier
    indexed: Count
    failed_ids: list[Identifier]


class Query(Contract):
    task_id: Identifier
    index_id: Identifier
    question: Text
    top_k: int = Field(default=5, ge=1, le=50)


class Evidence(Contract):
    evidence_id: Identifier
    source_id: Identifier
    source_version: Identifier
    locator: Text
    quote: Text
    score: float = Field(ge=0, le=1)


class SearchResult(Contract):
    evidence: list[Evidence]
    missing: bool
    answer: Text | None = None
    follow_up: Text | None = None


class ModelIn(Contract):
    task_id: Identifier
    agent: Text
    prompt: Text
    evidence: list[Evidence] | None = None
    file_ids: list[Identifier] | None = None


class ModelOut(Contract):
    request_id: Identifier
    mode: Literal["mock", "live"]
    model: Text
    content: str
    elapsed_ms: Count


def _without_nulls(value: JsonValue) -> JsonValue:
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value if v is not None]
    return value


class Event(Contract):
    event_id: Identifier
    task_id: Identifier
    step: Step
    tool: Text
    at: Timestamp
    status: Literal["ok", "error", "paused"]
    elapsed_ms: Count
    request_id: Identifier
    input: dict[str, JsonValue]
    output: dict[str, JsonValue]
    branch: Text | None = None
    model: Text | None = None
    endpoint: Text | None = None
    agent: Text | None = None
    evidence_ids: list[Identifier] | None = None

    @field_serializer("input", "output")
    def serialize_summary(self, value):
        return _without_nulls(value)


class Answer(Contract):
    issue_id: Identifier
    text: Text


class ExtractIn(Contract):
    task_id: Identifier
    question: Text
    evidence: list[Evidence] = Field(min_length=1)
    answers: list[Answer] | None = None


class TaskCreate(Contract):
    title: Text
    question: Text
    sources: list[Source] = Field(min_length=1)


class TaskState(Contract):
    task_id: Identifier
    revision: Count
    status: Literal[
        "ready", "running", "needs_evidence", "needs_answer", "needs_review", "failed", "complete"
    ]
    next_step: Step | None = None
    pending: Text | None = None
    version: Identifier | None = None
    issue_id: Identifier | None = None


class Command(Contract):
    revision: Count
    action: Literal["step", "run", "supplement", "answer", "approve", "reject", "retry"]
    step: Step | None = None
    source: Source | None = None
    issue_id: Identifier | None = None
    text: Text | None = None
    reviewer: Identifier | None = None

    @model_validator(mode="after")
    def required_fields(self) -> Self:
        required = {
            "step": ("step",),
            "supplement": ("source",),
            "answer": ("issue_id", "text"),
            "approve": ("reviewer",),
            "reject": ("reviewer", "text"),
        }
        for name in required.get(self.action, ()):
            if getattr(self, name) is None:
                raise ValueError(f"{self.action} 缺少 {name}")
        return self


class Quality(Contract):
    condition: Text
    metric: Text
    threshold: Text
    method: Text
    basis: Text


class Requirement(Contract):
    requirement_id: Identifier
    type: Literal["FR", "NFR", "BR"]
    role: Text
    description: Text
    evidence_ids: list[Identifier] = Field(min_length=1)
    acceptance: Text
    confirmed: bool
    quality: Quality | None = None
    constraints: list[Text] | None = None
    dependencies: list[Identifier] | None = None
    impact: list[Text] | None = None
    interpretation: Text | None = None
    priority: Literal["must", "should", "could", "wont"] | None = None
    rationale: Text | None = None
    test_ids: list[Identifier] | None = None

    @model_validator(mode="after")
    def require_quality(self) -> Self:
        if self.type == "NFR" and self.quality is None:
            raise ValueError("NFR 必须提供 quality")
        return self


class Issue(Contract):
    issue_id: Identifier
    kind: Literal["duplicate", "ambiguity", "missing", "conflict", "dependency", "risk"]
    question: Text
    evidence_ids: list[Identifier]
    requirement_ids: list[Identifier]
    status: Literal["open", "resolved"]
    answer: Text | None = None
    options: list[Text] | None = None
    reason: Text | None = None


class Draft(Contract):
    task_id: Identifier
    requirements: list[Requirement]
    issues: list[Issue]
    resource_limit: Text | None = None


class Review(Contract):
    revision: Count
    reviewer: Identifier
    decision: Literal["approve", "reject"]
    reason: Text | None = None

    @model_validator(mode="after")
    def require_reason(self) -> Self:
        if self.decision == "reject" and self.reason is None:
            raise ValueError("退回必须提供 reason")
        return self


class Trace(Contract):
    requirement_id: Identifier
    evidence_ids: list[Identifier] = Field(min_length=1)
    test_id: Identifier
    expected: Text
    actual: Text | None = None
    verdict: Literal["pending", "passed", "failed"]
    document_refs: list[Text] | None = None


class Release(Contract):
    version: Identifier
    task_id: Identifier
    approved_at: Timestamp
    reviewer: Identifier
    requirements: list[Requirement] = Field(min_length=1)
    traces: list[Trace]


class Task(Contract):
    state: TaskState
    input: TaskCreate
    index_id: Identifier | None = None
    search: SearchResult | None = None
    draft: Draft | None = None
    release: Release | None = None
