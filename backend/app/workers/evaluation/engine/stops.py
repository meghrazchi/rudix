"""Reasons a delivery stops working on a run before its items are done (R18-02)."""

from __future__ import annotations

from enum import StrEnum

from app.core.config import settings
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.enums import EvaluationRunStatus as RunStatus
from app.workers.evaluation import facade
from app.workers.evaluation.target import RunContext

_control = RunControlRepository()
_items = RunItemRepository()


class StopReason(StrEnum):
    drained = "drained"
    time = "time"
    cancel = "cancel"
    budget = "budget_exceeded"
    error_rate = "error_rate_exceeded"


async def cancel_requested(ctx: RunContext) -> bool:
    async with facade().SessionLocal() as session:
        run = await _control.get(
            session, organization_id=ctx.owner_organization_id, run_id=ctx.parsed_run_id
        )
    return run is not None and (
        run.status == RunStatus.cancelling.value or run.cancel_requested_at is not None
    )


def budget_reached(*, tokens: int, cost: float, run_max_cost: float | None = None) -> bool:
    max_tokens = settings.evaluation_max_run_tokens
    limits = (settings.evaluation_max_run_cost_usd, run_max_cost)
    max_cost = min((limit for limit in limits if limit is not None), default=None)
    return (max_tokens is not None and tokens >= max_tokens) or (
        max_cost is not None and cost >= max_cost
    )


def error_rate_exceeded(counts: dict[str, int]) -> bool:
    errored = counts.get(ItemStatus.errored.value, 0)
    finished = errored + counts.get(ItemStatus.scored.value, 0)
    if finished < settings.evaluation_error_rate_min_items:
        return False
    return errored / finished > settings.evaluation_max_error_rate


async def check_stop(ctx: RunContext) -> StopReason | None:
    """Cancel first, then budget, then error rate (read from the stored items)."""
    if await cancel_requested(ctx):
        return StopReason.cancel
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    async with facade().SessionLocal() as session:
        input_tokens, output_tokens, cost = await _items.usage_totals(
            session, organization_id=org, run_id=run_id
        )
        counts = await _items.status_counts(session, organization_id=org, run_id=run_id)
    if budget_reached(
        tokens=input_tokens + output_tokens,
        cost=float(cost),
        run_max_cost=ctx.run_config.max_cost_usd,
    ):
        return StopReason.budget
    if error_rate_exceeded(counts):
        return StopReason.error_rate
    return None
