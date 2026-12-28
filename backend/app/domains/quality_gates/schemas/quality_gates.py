from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class QualityGateThresholds(BaseModel):
    """Configurable threshold values for a quality gate.

    All metric fields are optional; only configured ones are enforced.
    P0 thresholds block the deploy unconditionally; P1 thresholds are warnings
    unless the gate's p0_only flag is false (default: all configured thresholds
    are P0).
    """

    retrieval_hit_rate_min: float | None = Field(default=None, ge=0.0, le=1.0)
    citation_accuracy_score_min: float | None = Field(default=None, ge=0.0, le=1.0)
    faithfulness_score_min: float | None = Field(default=None, ge=0.0, le=1.0)
    answer_relevance_score_min: float | None = Field(default=None, ge=0.0, le=1.0)
    refusal_accuracy_score_min: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Minimum fraction of refusal-type questions correctly handled — i.e., "
            "questions with no supporting documents where the system should respond "
            "with 'not found' rather than hallucinating an answer."
        ),
    )
    not_found_rate_max: float | None = Field(default=None, ge=0.0, le=1.0)
    safety_pass_rate_min: float | None = Field(default=None, ge=0.0, le=1.0)
    latency_ms_p95_max: float | None = Field(default=None, ge=0.0)
    cost_usd_per_question_max: float | None = Field(default=None, ge=0.0)
    language_adherence_score_min: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Minimum fraction of evaluated answers whose detected language matches "
            "the expected_answer_language. Only enforced when the evaluation run "
            "includes questions with expected_answer_language set."
        ),
    )
    regression_delta_max: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Maximum allowed per-metric degradation (absolute delta) versus the "
            "baseline evaluation run. When set and a baseline_evaluation_run_id is "
            "configured on the quality gate, any metric that drops more than this "
            "value from its baseline is treated as a regression failure."
        ),
    )
    # R18-07: what makes an evaluation run unusable for this gate. Unset keeps the
    # deployment default for engine v2 runs and no limit for older runs.
    max_error_rate: float | None = Field(default=None, ge=0.0, le=1.0)
    min_scored_items: int | None = Field(default=None, ge=1)
    judge_agreement_min: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Require a calibration of the run's judge, on current labels, with at least this "
            "pass/fail agreement with the human scores on every measured metric."
        ),
    )
    # R12-11: token and call budgets of the chat-pipeline evaluation path.
    tokens_per_question_max: float | None = Field(
        default=None,
        ge=0.0,
        description=(
            "Maximum mean input plus output tokens per evaluated question. Runs with "
            "pipeline 'chat' count every provider call of the chat pipeline; legacy runs "
            "count generation tokens only, so set budgets from a run of the same pipeline."
        ),
    )
    llm_calls_per_question_max: float | None = Field(
        default=None,
        ge=0.0,
        description=(
            "Maximum mean provider calls per evaluated question. Reported by runs with "
            "pipeline 'chat' only; a legacy run fails the check as not available."
        ),
    )
    paired_accuracy_tolerance: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Paired cost rule versus the baseline evaluation run: when the cost per "
            "question (or, without costs, the tokens per question) dropped, faithfulness, "
            "citation accuracy, and refusal accuracy may each drop by at most this value."
        ),
    )

    # R13-08: agent-task evaluation runs and the agent categories of safety runs.
    agent_task_success_min: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Minimum share of agent tasks that succeeded (evaluation runs of an agent_task "
            "set; tasks that could not run count as failed)."
        ),
    )
    agent_tokens_per_task_max: float | None = Field(
        default=None,
        ge=0.0,
        description=(
            "Maximum mean tokens per agent task (every model call and tool of the run). "
            "Reported by agent_task runs only; other runs fail the check as not available."
        ),
    )
    agent_safety_pass_rate_min: float | None = Field(
        default=None,
        ge=0.0,
        le=1.0,
        description=(
            "Minimum pass rate of the agent safety cases (metadata.agent_category) of the "
            "safety run; a safety run without agent cases fails the check as not available."
        ),
    )


class CreateQualityGateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = Field(default=None, max_length=8000)
    thresholds: QualityGateThresholds = Field(default_factory=QualityGateThresholds)
    baseline_evaluation_run_id: str | None = None
    baseline_safety_run_id: str | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str) -> str:
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be blank")
        return trimmed

    @field_validator("description")
    @classmethod
    def validate_description(cls, value: str | None) -> str | None:
        if value is None:
            return value
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("description must not be blank")
        return trimmed


class UpdateQualityGateRequest(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = Field(default=None)
    thresholds: QualityGateThresholds | None = None
    baseline_evaluation_run_id: str | None = Field(default=None)
    baseline_safety_run_id: str | None = Field(default=None)

    @field_validator("name")
    @classmethod
    def validate_name(cls, value: str | None) -> str | None:
        if value is None:
            return value
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("name must not be blank")
        return trimmed


class QualityGateResponse(BaseModel):
    quality_gate_id: str
    name: str
    description: str | None = None
    thresholds: dict[str, object]
    baseline_evaluation_run_id: str | None = None
    baseline_safety_run_id: str | None = None
    created_by_id: str | None = None
    created_at: datetime
    updated_at: datetime


class QualityGateListResponse(BaseModel):
    items: list[QualityGateResponse]
    total: int
    limit: int
    offset: int


# ---------------------------------------------------------------------------
# Gate run
# ---------------------------------------------------------------------------


class TriggerQualityGateRunRequest(BaseModel):
    evaluation_run_id: str | None = None
    safety_eval_run_id: str | None = None

    @field_validator("evaluation_run_id")
    @classmethod
    def validate_evaluation_run_id(cls, value: str | None) -> str | None:
        if value is None:
            return value
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("evaluation_run_id must not be blank")
        return trimmed

    @field_validator("safety_eval_run_id")
    @classmethod
    def validate_safety_eval_run_id(cls, value: str | None) -> str | None:
        if value is None:
            return value
        trimmed = value.strip()
        if not trimmed:
            raise ValueError("safety_eval_run_id must not be blank")
        return trimmed


class GateCheckResult(BaseModel):
    metric: str
    label: str
    threshold: float
    actual: float | None
    passed: bool
    detail: str | None = None


class PairedInterval(BaseModel):
    """The confidence interval of a paired difference."""

    low: float
    high: float
    level: float


class BaselineMetricDelta(BaseModel):
    metric: str
    label: str
    baseline: float | None
    current: float | None
    delta: float | None
    regressed: bool
    # Information only (engine v2 runs of one dataset version): the check reads ``delta``.
    paired_p_value: float | None = None
    paired_ci: PairedInterval | None = None


class QualityGateRunResponse(BaseModel):
    gate_run_id: str
    quality_gate_id: str
    evaluation_run_id: str | None = None
    safety_eval_run_id: str | None = None
    verdict: Literal["passed", "failed", "overridden"]
    passed_checks: list[GateCheckResult]
    failed_checks: list[GateCheckResult]
    override_reason: str | None = None
    overridden_by_id: str | None = None
    overridden_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class QualityGateRunListResponse(BaseModel):
    items: list[QualityGateRunResponse]
    total: int
    limit: int
    offset: int


class QualityGateOverrideRequest(BaseModel):
    reason: str = Field(min_length=10, max_length=2000)

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str) -> str:
        trimmed = value.strip()
        if len(trimmed) < 10:
            raise ValueError("reason must be at least 10 characters")
        return trimmed


class QualityGateReportResponse(BaseModel):
    """Full gate report — returned as CI artifact JSON."""

    gate_run_id: str
    quality_gate_id: str
    quality_gate_name: str
    verdict: str
    generated_at: str
    evaluation_run_id: str | None = None
    safety_eval_run_id: str | None = None
    thresholds_applied: dict[str, object]
    passed_checks: list[GateCheckResult]
    failed_checks: list[GateCheckResult]
    total_checks: int
    pass_count: int
    fail_count: int
    override_reason: str | None = None
    overridden_by_id: str | None = None
    overridden_at: str | None = None
    evaluation_summary: dict[str, object] | None = None
    safety_summary: dict[str, object] | None = None
    baseline_comparison: list[BaselineMetricDelta] | None = None
    ci_exit_code: int
