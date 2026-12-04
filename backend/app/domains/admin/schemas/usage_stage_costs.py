"""Response of ``GET /admin/usage/stage-costs`` (0.9.0, R09-09)."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, Field


class StageCostRow(BaseModel):
    """Totals of one token-ledger stage over the window (completed and cancelled runs)."""

    stage: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    # R12-01: prompt tokens served from the provider's cache, and the number of calls.
    cached_tokens: int = 0
    call_count: int = 0
    # R12-04: prompt tokens written to the provider's cache (Anthropic reports them).
    cache_write_tokens: int = 0
    # ``None`` when no entry of the stage carried a cost (for example a local model).
    cost_usd: float | None = None
    # True when any entry was estimated (a provider stream that reported no usage).
    estimated: bool = False
    run_count: int = 0


class PlanCostRow(BaseModel):
    """Cost per answered question of one plan key (``unrecorded`` before 0.9.0)."""

    plan_key: str
    question_count: int = 0
    cancelled_count: int = 0
    cost_usd: float | None = None
    cost_per_question_usd: float | None = None


class UsageStageCostsResponse(BaseModel):
    organization_id: str
    from_date: date
    to_date: date
    # Completed chat runs (``chat.completion``); cancelled runs are counted separately and
    # their spend is included in every cost below.
    question_count: int = 0
    cancelled_count: int = 0
    # Completed runs recorded before per-call ledgers existed: counted, no stage breakdown.
    unrecorded_breakdown_count: int = 0
    total_cost_usd: float | None = None
    cost_per_question_usd: float | None = None
    stages: list[StageCostRow] = Field(default_factory=list)
    plans: list[PlanCostRow] = Field(default_factory=list)
