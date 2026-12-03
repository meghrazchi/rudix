"""Per-stage chat cost and cost per question for one organisation (0.9.0, R09-09).

Reads ``usage_events`` of type ``chat.completion`` and ``chat.completion.cancelled`` in a
date window (at most ``MAX_WINDOW_DAYS``), scoped to the organisation, on the reporting
session. Each completed run carries ``metadata.stage_costs`` (0.9.0) or, from 0.5.0, the
per-call ``token_ledger`` list; a cancelled run carries the per-stage ``token_ledger``
mapping (with ``cost_usd`` from 0.9.0). Runs older than the ledger are counted without a
breakdown. The run's total cost is the ``cost_usd`` column. Aggregation happens in Python
over the JSON so it is the same on SQLite and PostgreSQL; only ids, counts, labels, and
amounts are read.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.admin.schemas.usage_stage_costs import (
    PlanCostRow,
    StageCostRow,
    UsageStageCostsResponse,
)
from app.models.usage import UsageEvent

MAX_WINDOW_DAYS = 90
DEFAULT_WINDOW_DAYS = 30
STREAM_BATCH_SIZE = 1000
COMPLETED_EVENT = "chat.completion"
CANCELLED_EVENT = "chat.completion.cancelled"
UNRECORDED_PLAN = "unrecorded"
OTHER_LABEL = "other"
_LABEL_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")


class InvalidDateRangeError(ValueError):
    """The window is reversed or longer than ``MAX_WINDOW_DAYS``."""


def resolve_window(
    from_date: date | None, to_date: date | None, *, today: date
) -> tuple[date, date]:
    end = to_date or today
    start = from_date or (end - timedelta(days=DEFAULT_WINDOW_DAYS - 1))
    if start > end:
        raise InvalidDateRangeError("from must not be after to")
    if (end - start).days + 1 > MAX_WINDOW_DAYS:
        raise InvalidDateRangeError(f"the window is limited to {MAX_WINDOW_DAYS} days")
    return start, end


def _label(value: object, *, missing: str) -> str:
    if value is None:
        return missing
    if isinstance(value, str) and _LABEL_RE.match(value):
        return value
    return OTHER_LABEL


def _int(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def _decimal(value: object) -> Decimal | None:
    if isinstance(value, bool) or not isinstance(value, int | float | Decimal):
        return None
    return Decimal(str(value))


@dataclass
class _StageTotals:
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cache_write_tokens: int = 0
    calls: int = 0
    cost: Decimal | None = None
    estimated: bool = False
    runs: int = 0

    def add(self, entry: Mapping[str, Any]) -> None:
        self.prompt_tokens += _int(entry.get("prompt_tokens"))
        self.completion_tokens += _int(entry.get("completion_tokens"))
        self.cached_tokens += _int(entry.get("cached_tokens"))
        self.cache_write_tokens += _int(entry.get("cache_write_tokens"))
        # Runs before R12-01 carry no call count: each entry counts as one call.
        self.calls += _int(entry["calls"]) if "calls" in entry else 1
        cost = _decimal(entry.get("cost_usd"))
        if cost is not None:
            self.cost = (self.cost or Decimal("0")) + cost
        self.estimated = self.estimated or entry.get("estimated") is True


@dataclass
class _PlanTotals:
    questions: int = 0
    cancelled: int = 0
    cost: Decimal | None = None


@dataclass
class _Totals:
    questions: int = 0
    cancelled: int = 0
    unrecorded: int = 0
    cost: Decimal | None = None
    stages: dict[str, _StageTotals] = field(default_factory=dict)
    plans: dict[str, _PlanTotals] = field(default_factory=dict)


def _stage_entries(event_type: str, metadata: Mapping[str, Any]) -> dict[str, list[Mapping]]:
    """Per-stage entries of one run, keyed by stage label; empty without a breakdown."""
    grouped: dict[str, list[Mapping]] = {}
    stage_costs = metadata.get("stage_costs")
    ledger = metadata.get("token_ledger")
    if event_type == COMPLETED_EVENT and isinstance(stage_costs, Mapping):
        items: Iterable[tuple[object, object]] = stage_costs.items()
    elif isinstance(ledger, Mapping):  # cancelled runs: {stage: totals}
        items = ledger.items()
    elif isinstance(ledger, list):  # completed runs before 0.9.0: one entry per call
        items = ((entry.get("stage"), entry) for entry in ledger if isinstance(entry, Mapping))
    else:
        return grouped
    for stage, entry in items:
        if isinstance(entry, Mapping):
            grouped.setdefault(_label(stage, missing=OTHER_LABEL), []).append(entry)
    return grouped


def _add_event(
    totals: _Totals, event_type: str, cost: Decimal | None, metadata: Mapping[str, Any]
) -> None:
    plan = totals.plans.setdefault(
        _label(metadata.get("plan_key"), missing=UNRECORDED_PLAN), _PlanTotals()
    )
    if event_type == COMPLETED_EVENT:
        totals.questions += 1
        plan.questions += 1
    else:
        totals.cancelled += 1
        plan.cancelled += 1
    if cost is not None:
        totals.cost = (totals.cost or Decimal("0")) + cost
        plan.cost = (plan.cost or Decimal("0")) + cost
    grouped = _stage_entries(event_type, metadata)
    if not grouped and event_type == COMPLETED_EVENT:
        totals.unrecorded += 1
    for stage, entries in grouped.items():
        stage_totals = totals.stages.setdefault(stage, _StageTotals())
        stage_totals.runs += 1
        for entry in entries:
            stage_totals.add(entry)


def _float(value: Decimal | None) -> float | None:
    return float(value) if value is not None else None


def _per_question(cost: Decimal | None, questions: int) -> float | None:
    if cost is None or questions <= 0:
        return None
    return float(cost / questions)


def _response(
    totals: _Totals, *, organization_id: UUID, start: date, end: date
) -> UsageStageCostsResponse:
    stages = [
        StageCostRow(
            stage=stage,
            prompt_tokens=t.prompt_tokens,
            completion_tokens=t.completion_tokens,
            cached_tokens=t.cached_tokens,
            call_count=t.calls,
            cache_write_tokens=t.cache_write_tokens,
            cost_usd=_float(t.cost),
            estimated=t.estimated,
            run_count=t.runs,
        )
        for stage, t in totals.stages.items()
    ]
    stages.sort(key=lambda row: (-(row.cost_usd or 0.0), row.stage))
    plans = [
        PlanCostRow(
            plan_key=key,
            question_count=p.questions,
            cancelled_count=p.cancelled,
            cost_usd=_float(p.cost),
            cost_per_question_usd=_per_question(p.cost, p.questions),
        )
        for key, p in sorted(totals.plans.items())
    ]
    return UsageStageCostsResponse(
        organization_id=str(organization_id),
        from_date=start,
        to_date=end,
        question_count=totals.questions,
        cancelled_count=totals.cancelled,
        unrecorded_breakdown_count=totals.unrecorded,
        total_cost_usd=_float(totals.cost),
        cost_per_question_usd=_per_question(totals.cost, totals.questions),
        stages=stages,
        plans=plans,
    )


async def get_stage_costs(
    db_session: AsyncSession,
    *,
    organization_id: UUID,
    from_date: date | None,
    to_date: date | None,
    today: date | None = None,
) -> UsageStageCostsResponse:
    start, end = resolve_window(from_date, to_date, today=today or datetime.now(UTC).date())
    window_start = datetime.combine(start, time.min, tzinfo=UTC)
    window_end = datetime.combine(end + timedelta(days=1), time.min, tzinfo=UTC)
    statement = (
        select(UsageEvent.event_type, UsageEvent.cost_usd, UsageEvent.metadata_json)
        .where(
            UsageEvent.organization_id == organization_id,
            UsageEvent.event_type.in_((COMPLETED_EVENT, CANCELLED_EVENT)),
            UsageEvent.created_at >= window_start,
            UsageEvent.created_at < window_end,
        )
        # A 90-day window can hold many runs: stream them in batches so memory stays
        # bounded by the batch, not by the window.
        .execution_options(yield_per=STREAM_BATCH_SIZE)
    )
    totals = _Totals()
    rows = await db_session.stream(statement)
    async for event_type, cost, metadata in rows:
        _add_event(
            totals,
            event_type,
            Decimal(str(cost)) if cost is not None else None,
            metadata if isinstance(metadata, Mapping) else {},
        )
    return _response(totals, organization_id=organization_id, start=start, end=end)
