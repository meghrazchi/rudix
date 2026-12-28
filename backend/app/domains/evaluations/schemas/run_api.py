"""Request and response shapes of the 1.8.0 run routes (R18-09)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class RunDryRunJudge(BaseModel):
    provider: str
    model: str
    same_model_as_answer: bool
    blocked: bool


class RunDryRunResponse(BaseModel):
    dry_run: Literal[True] = True
    items: int
    questions: int
    dataset_version: int | None = None
    draft: bool = False
    engine_v2: bool
    within_item_limit: bool
    max_cost_usd: float | None = None
    # ``estimate_run``: basis, items, model_calls, tokens and a cost range.
    estimate: dict[str, object]
    judge: RunDryRunJudge | None = None


class RunActionResponse(BaseModel):
    evaluation_run_id: str
    status: str


class RunItemReview(BaseModel):
    metric: str
    judge_score: float | None = None
    override_score: float
    reason: str
    reviewer_id: str | None = None
    updated_at: datetime


class RunItemResult(BaseModel):
    evaluation_result_id: str
    generated_answer: str | None = None
    retrieval_score: float | None = None
    faithfulness_score: float | None = None
    citation_accuracy_score: float | None = None
    answer_relevance_score: float | None = None
    latency_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None
    judge_model: str | None = None
    judge_prompt_version: str | None = None
    judge_error_code: str | None = None
    details: dict[str, object] = Field(default_factory=dict)


class RunItemResponse(BaseModel):
    item_id: str
    evaluation_question_id: str
    question: str
    target_index: int
    trial: int
    status: str
    attempt: int
    error_code: str | None = None
    duration_ms: int | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None
    # D21: the answer and judge rationales are withheld from this caller.
    answer_restricted: bool = False
    result: RunItemResult | None = None
    reviews: list[RunItemReview] = Field(default_factory=list)


class RunItemListResponse(BaseModel):
    items: list[RunItemResponse]
    next_cursor: str | None = None


class ReviewRequest(BaseModel):
    metric: str = Field(min_length=1, max_length=32)
    score: float = Field(ge=0, le=1, allow_inf_nan=False)
    reason: str = Field(min_length=1, max_length=500)


class ReferenceRunRequest(BaseModel):
    # ``null`` removes the pin.
    run_id: str | None = Field(default=None, max_length=64)


class ReferenceRunResponse(BaseModel):
    evaluation_set_id: str
    reference_run_id: str | None = None


class ComparisonItem(BaseModel):
    question_id: str
    question: str | None = None
    change: Literal["regressed", "fixed"]
    reference_item_id: str
    candidate_item_id: str
    reference_answer: str | None = None
    candidate_answer: str | None = None
    reference_answer_restricted: bool = False
    candidate_answer_restricted: bool = False


class ComparisonItemListResponse(BaseModel):
    items: list[ComparisonItem]
    next_after_question_id: str | None = None


class CalibrationExampleRequest(BaseModel):
    question: str = Field(min_length=1, max_length=20_000)
    answer: str = Field(min_length=1, max_length=50_000)
    expected_answer: str | None = Field(default=None, max_length=20_000)
    context: list[str] = Field(default_factory=list, max_length=50)
    # Metric name to a score from 0 to 1.
    human_scores: dict[str, float] = Field(min_length=1, max_length=8)


class CalibrationExampleResponse(BaseModel):
    example_id: str
    question: str
    answer: str
    expected_answer: str | None = None
    context: list[str]
    human_scores: dict[str, float]
    created_at: datetime


class CalibrationExampleListResponse(BaseModel):
    items: list[CalibrationExampleResponse]
    next_after_id: str | None = None


class CalibrationJudge(BaseModel):
    provider: str
    model: str
    prompt_version: str


class CalibrationStatusResponse(BaseModel):
    judge: CalibrationJudge
    verified: bool
    stale: bool
    example_count: int
    judge_errors: int = 0
    computed_at: str | None = None
    metrics: dict[str, object] = Field(default_factory=dict)


class CalibrationStartResponse(BaseModel):
    calibration_id: str
