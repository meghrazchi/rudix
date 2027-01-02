from __future__ import annotations

from decimal import Decimal
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.domains.chat.schemas.chat import SentenceSourceResponse, SourceScopeRequest

# The kinds of agent tasks with fixed steps and a report (``services/workflows``).
WorkflowType = Literal[
    "audit_evidence_pack",
    "policy_comparison",
    "contract_obligation_analysis",
    "onboarding_faq_preparation",
    "connector_content_summarization",
    "low_confidence_answer_investigation",
]


class AgentRuntimeMode(StrEnum):
    auto = "auto"
    answer = "answer"
    summarize = "summarize"
    compare = "compare"


class AgentRuntimeEngine(StrEnum):
    """How a run chooses its tools (R13-01, ``AGENT_RUNTIME_MODE``)."""

    plan = "plan"
    tool_loop = "tool_loop"


class AgentBudgetConfig(BaseModel):
    max_steps: int = Field(default=12, ge=1, le=200)
    max_runtime_ms: int = Field(default=120_000, ge=500, le=3_600_000)
    max_tool_calls: int = Field(default=30, ge=1, le=500)
    max_total_tokens: int | None = Field(default=None, ge=1, le=10_000_000)
    max_total_cost_usd: Decimal | None = Field(default=None, ge=Decimal("0"), le=Decimal("1000000"))


class AgentRuntimeRequest(BaseModel):
    model_config = ConfigDict(frozen=True)

    objective: str = Field(min_length=3, max_length=4000)
    mode: AgentRuntimeMode = AgentRuntimeMode.auto
    # Set: the run takes the fixed steps of this kind of task, in the worker, and ends with
    # ``outcome.report``. ``mode`` then follows from the kind of task.
    workflow_type: WorkflowType | None = None
    question: str | None = Field(default=None, max_length=4000)
    document_query: str | None = Field(default=None, max_length=512)
    document_ids: list[str] = Field(default_factory=list, max_length=200)
    source_scope: SourceScopeRequest | None = None
    top_k: int | None = Field(default=None, ge=1, le=200)
    rerank: bool | None = None
    approval_ids: dict[str, str] = Field(default_factory=dict, max_length=64)
    budget: AgentBudgetConfig | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("objective")
    @classmethod
    def validate_objective(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("objective must not be blank")
        return normalized

    @field_validator("question", "document_query")
    @classmethod
    def validate_optional_trimmed_strings(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        return normalized or None

    @field_validator("document_ids")
    @classmethod
    def validate_document_ids(cls, value: list[str]) -> list[str]:
        normalized_values: list[str] = []
        seen: set[str] = set()
        for raw_value in value:
            normalized = raw_value.strip()
            if not normalized or normalized in seen:
                continue
            seen.add(normalized)
            normalized_values.append(normalized)
        return normalized_values

    @field_validator("approval_ids")
    @classmethod
    def validate_approval_ids(cls, value: dict[str, str]) -> dict[str, str]:
        normalized: dict[str, str] = {}
        for raw_tool_name, raw_approval_id in value.items():
            tool_name = raw_tool_name.strip()
            approval_id = raw_approval_id.strip()
            if not tool_name or not approval_id:
                continue
            normalized[tool_name] = approval_id
        return normalized


class AgentPlanPreviewResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    objective: str
    mode: AgentRuntimeMode
    plan: list[PlannedToolSelection]
    workflow_type: str | None = None
    planner_strategy: str = "standard"
    planner_high_risk: bool = False
    requires_approval: bool = False
    requested_actions: list[str] = Field(default_factory=list)
    request: AgentRuntimeRequest


class PlannedToolSelection(BaseModel):
    model_config = ConfigDict(frozen=True)

    step_name: str = Field(min_length=3, max_length=120)
    tool_name: str = Field(min_length=3, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    rationale: str | None = Field(default=None, max_length=800)


class AgentRuntimeError(BaseModel):
    code: str = Field(min_length=3, max_length=64)
    message: str = Field(min_length=1, max_length=400)
    retryable: bool = False
    request_id: str | None = Field(default=None, max_length=128)
    details: dict[str, Any] = Field(default_factory=dict)


class WorkflowReportDocument(BaseModel):
    document_id: str
    filename: str
    passages: int


class WorkflowReportSection(BaseModel):
    """``sources`` and the numbers in the text are 1-based positions in ``citations`` of the
    outcome; ``sentence_sources`` positions count in ``body``."""

    key: str
    title: str
    body: str
    not_found: bool
    reason: str | None = None
    sources: list[int] = Field(default_factory=list)
    sentence_sources: list[SentenceSourceResponse] | None = None
    confidence: dict[str, Any] = Field(default_factory=dict)


class WorkflowReport(BaseModel):
    workflow_type: WorkflowType
    sections: list[WorkflowReportSection]
    documents: list[WorkflowReportDocument]
    # Chosen documents that were not read: no access, not ready, or over the limit.
    left_out: int = 0
    # Statements that were written but had no source, and so are not in the sections.
    removed: int = 0


class AgentRuntimeOutcome(BaseModel):
    answer: str
    citations: list[dict[str, Any]] = Field(default_factory=list)
    # Which sentence of ``answer`` rests on which of ``citations``; ``None``: not known.
    sentence_sources: list[SentenceSourceResponse] | None = None
    confidence: dict[str, Any] = Field(default_factory=dict)
    not_found: bool = False
    mode: AgentRuntimeMode
    # R13-01: set when a ``tool_loop`` run stopped at a budget (``steps``, ``tool_calls``,
    # ``runtime``, ``tokens``, ``cost``) and answered with the evidence it had.
    budget_reached: str | None = None
    # The result of a run with a ``workflow_type``.
    report: WorkflowReport | None = None


class AgentRuntimeResult(BaseModel):
    run_id: str
    status: str
    steps_executed: int = 0
    tool_calls_executed: int = 0
    total_tokens: int = 0
    total_cost_usd: Decimal = Decimal("0")
    outcome: AgentRuntimeOutcome | None = None
    error: AgentRuntimeError | None = None
