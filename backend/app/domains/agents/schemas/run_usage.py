"""Per-step usage of an agent run for the run detail response (1.3.0, R13-09).

The detail view reads the run's usage ledger (``usage_ledger``): one entry per model call,
tool step, and final answer with counts, durations, names, and outcome codes. Nothing in an
entry is an argument, a result, a prompt, or document text, so the view needs no redaction.
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field

MAX_USAGE_ENTRIES = 200


class AgentRunUsageEntry(BaseModel):
    kind: str
    sequence: int = 0
    name: str = ""
    model: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    cost_usd: str = "0"
    duration_ms: int = 0
    outcome: str | None = None
    stop_reason: str | None = None
    cache_hit: bool = False


class AgentRunUsageTotals(BaseModel):
    input_tokens: int = 0
    output_tokens: int = 0
    cached_tokens: int = 0
    total_tokens: int = 0
    cost_usd: str = "0"
    model_calls: int = 0
    tool_steps: int = 0
    cache_hits: int = 0


class AgentRunUsage(BaseModel):
    entries: list[AgentRunUsageEntry] = Field(default_factory=list)
    totals: AgentRunUsageTotals = Field(default_factory=AgentRunUsageTotals)
    truncated: bool = False


def _int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _cost(value: Any) -> Decimal:
    try:
        return max(Decimal(str(value)), Decimal("0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _text(value: Any) -> str | None:
    return value.strip()[:120] if isinstance(value, str) and value.strip() else None


def _entry(raw: dict[str, Any]) -> AgentRunUsageEntry:
    return AgentRunUsageEntry(
        kind=_text(raw.get("kind")) or "tool",
        sequence=_int(raw.get("sequence")),
        name=_text(raw.get("name")) or "",
        model=_text(raw.get("model")),
        input_tokens=_int(raw.get("input_tokens")),
        output_tokens=_int(raw.get("output_tokens")),
        cached_tokens=_int(raw.get("cached_tokens")),
        total_tokens=_int(raw.get("total_tokens")),
        cost_usd=str(_cost(raw.get("cost_usd"))),
        duration_ms=_int(raw.get("duration_ms")),
        outcome=_text(raw.get("outcome")),
        stop_reason=_text(raw.get("stop_reason")),
        cache_hit=raw.get("cache_hit") is True,
    )


def run_usage_from_ledger(stored: Any) -> AgentRunUsage | None:
    """The usage view of a stored ledger; None for a run without one (plan runs, old runs)."""
    entries = stored.get("entries") if isinstance(stored, dict) else None
    if not isinstance(entries, list) or not entries:
        return None
    rows = [_entry(raw) for raw in entries if isinstance(raw, dict)]
    totals = AgentRunUsageTotals(
        input_tokens=sum(row.input_tokens for row in rows),
        output_tokens=sum(row.output_tokens for row in rows),
        cached_tokens=sum(row.cached_tokens for row in rows),
        total_tokens=sum(row.total_tokens for row in rows),
        cost_usd=str(sum((Decimal(row.cost_usd) for row in rows), Decimal("0"))),
        model_calls=sum(1 for row in rows if row.kind == "model"),
        tool_steps=sum(1 for row in rows if row.kind == "tool"),
        cache_hits=sum(1 for row in rows if row.cache_hit),
    )
    return AgentRunUsage(
        entries=rows[:MAX_USAGE_ENTRIES],
        totals=totals,
        truncated=len(rows) > MAX_USAGE_ENTRIES,
    )
