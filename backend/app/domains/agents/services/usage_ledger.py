"""Per-step usage ledger of an agent run (1.3.0, R13-07).

Every model call, tool step, and final answer of a run adds one entry. The ledger is the
source of the run's usage event (tokens, cost, model), of the run trace in Langfuse, and of
the model-call events in the trace replay, so a run's usage is no longer read from its last
step only. Entries hold counts, durations, names, and outcome codes; never arguments,
results, prompts, or document text.

The ledger is stored on ``agent_runs.usage_ledger`` (``{"entries": [...], "usage_recorded":
n}``) and restored when a worker resumes the run. ``usage_recorded`` is how many entries
earlier usage events (written when a run waits for approval) already counted, so every entry
is counted by exactly one event.

Entry keys: ``kind`` (``model``, ``tool``, ``final``), ``sequence``, ``name`` (tool name or
``model``), ``model``, ``input_tokens``, ``output_tokens``, ``cached_tokens``,
``total_tokens`` (what the run's token total grew by), ``cost_usd`` (decimal string),
``duration_ms``, ``outcome``, ``stop_reason``, ``result_bytes``, ``cache_hit``, ``at``.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

from app.core.metrics_agent_runs import record_agent_step
from app.domains.agents.schemas import ToolResult
from app.domains.agents.services.runtime_context import _RuntimeContext, safe_int

KIND_MODEL = "model"
KIND_TOOL = "tool"
KIND_FINAL = "final"


@dataclass(frozen=True)
class LedgerTotals:
    """Sums over ledger entries."""

    input_tokens: int
    output_tokens: int
    cached_tokens: int
    total_tokens: int
    cost_usd: Decimal
    steps: int
    model: str | None


def _cost(value: Any) -> Decimal:
    try:
        return max(Decimal(str(value)), Decimal("0"))
    except (InvalidOperation, ValueError):
        return Decimal("0")


def _usage_of(output: dict[str, Any] | None) -> dict[str, Any]:
    debug = (output or {}).get("debug")
    usage = debug.get("usage") if isinstance(debug, dict) else None
    return usage if isinstance(usage, dict) else {}


def _model_of(output: dict[str, Any] | None) -> str | None:
    debug = (output or {}).get("debug")
    model = debug.get("llm_model") if isinstance(debug, dict) else None
    return model.strip() if isinstance(model, str) and model.strip() else None


def _append(context: _RuntimeContext, entry: dict[str, Any]) -> None:
    entry["at"] = datetime.now(tz=UTC).isoformat()
    context.ledger.append(entry)
    record_agent_step(str(entry["kind"]))


def record_model_call(
    context: _RuntimeContext,
    *,
    sequence: int,
    model: str,
    input_tokens: int,
    output_tokens: int,
    cached_tokens: int,
    cost_usd: Decimal,
    stop_reason: str | None,
    duration_ms: int,
    tool_calls_requested: int,
) -> None:
    """One model call of a ``tool_loop`` run."""
    _append(
        context,
        {
            "kind": KIND_MODEL,
            "sequence": sequence,
            "name": "model",
            "model": model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": cached_tokens,
            "total_tokens": input_tokens + output_tokens,
            "cost_usd": str(cost_usd),
            "duration_ms": duration_ms,
            "outcome": "success",
            "stop_reason": stop_reason,
            "tool_calls_requested": tool_calls_requested,
        },
    )


def record_tool_step(
    context: _RuntimeContext,
    *,
    sequence: int,
    tool_name: str,
    outcome: str,
    duration_ms: int,
    output: dict[str, Any] | None = None,
    cache_hit: bool = False,
    total_tokens: int = 0,
    cost_usd: Decimal = Decimal("0"),
) -> None:
    """One tool step; ``total_tokens`` and ``cost_usd`` are what the step added to the run
    (embedding, model, and rerank calls the tool made)."""
    usage = _usage_of(output)
    input_tokens = (
        safe_int(usage.get("embedding_prompt_tokens"))
        + safe_int(usage.get("llm_prompt_tokens"))
        + safe_int(usage.get("rerank_prompt_tokens"))
    )
    output_tokens = safe_int(usage.get("llm_completion_tokens")) + safe_int(
        usage.get("rerank_completion_tokens")
    )
    if input_tokens == 0 and output_tokens == 0:
        input_tokens = total_tokens
    result_bytes = (
        len(json.dumps(output, ensure_ascii=False, default=str).encode("utf-8")) if output else 0
    )
    _append(
        context,
        {
            "kind": KIND_TOOL,
            "sequence": sequence,
            "name": tool_name,
            "model": _model_of(output),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cached_tokens": 0,
            "total_tokens": total_tokens,
            "cost_usd": str(cost_usd),
            "duration_ms": duration_ms,
            "outcome": outcome,
            "result_bytes": result_bytes,
            "cache_hit": cache_hit,
        },
    )


def record_tool_result(
    context: _RuntimeContext,
    *,
    sequence: int,
    tool_name: str,
    result: ToolResult,
    total_tokens: int = 0,
    cost_usd: Decimal = Decimal("0"),
) -> None:
    """One tool step from its ``ToolResult``: ``success``, or the error code."""
    error = result.error
    record_tool_step(
        context,
        sequence=sequence,
        tool_name=tool_name,
        outcome="success"
        if result.success
        else (error.code.value if error is not None else "internal_error"),
        duration_ms=result.latency_ms or 0,
        output=result.output if result.success else None,
        cache_hit=result.cache_hit,
        total_tokens=total_tokens,
        cost_usd=cost_usd,
    )


def record_final_answer(
    context: _RuntimeContext,
    *,
    output: dict[str, Any],
    total_tokens: int,
    cost_usd: Decimal,
    duration_ms: int,
) -> None:
    """The grounded final generation and verification of a ``tool_loop`` run."""
    _append(
        context,
        {
            "kind": KIND_FINAL,
            "sequence": context.model_calls + 1,
            "name": "final_answer",
            "model": _model_of(output),
            "input_tokens": total_tokens,
            "output_tokens": 0,
            "cached_tokens": 0,
            "total_tokens": total_tokens,
            "cost_usd": str(cost_usd),
            "duration_ms": duration_ms,
            "outcome": "success",
        },
    )


def ledger_event(entry: dict[str, Any]) -> dict[str, Any]:
    """The ``agent.model.completed`` payload of a model-call entry: counts and the stop
    reason (the stream keeps only allow-listed scalar keys)."""
    return {
        "sequence": entry.get("sequence"),
        "status": entry.get("outcome"),
        "input_tokens": entry.get("input_tokens"),
        "output_tokens": entry.get("output_tokens"),
        "cached_tokens": entry.get("cached_tokens"),
        "stop_reason": entry.get("stop_reason"),
        "tool_calls_requested": entry.get("tool_calls_requested"),
    }


def totals(entries: list[dict[str, Any]]) -> LedgerTotals:
    """Sums of ``entries``; ``model`` is the last model any entry names."""
    model: str | None = None
    for entry in entries:
        name = entry.get("model")
        if isinstance(name, str) and name:
            model = name
    return LedgerTotals(
        input_tokens=sum(safe_int(entry.get("input_tokens")) for entry in entries),
        output_tokens=sum(safe_int(entry.get("output_tokens")) for entry in entries),
        cached_tokens=sum(safe_int(entry.get("cached_tokens")) for entry in entries),
        total_tokens=sum(safe_int(entry.get("total_tokens")) for entry in entries),
        cost_usd=sum((_cost(entry.get("cost_usd")) for entry in entries), Decimal("0")),
        steps=len(entries),
        model=model,
    )


def unrecorded(context: _RuntimeContext) -> list[dict[str, Any]]:
    """Entries no usage event counted yet."""
    return context.ledger[context.ledger_recorded :]


def payload(context: _RuntimeContext) -> dict[str, Any]:
    """The ``agent_runs.usage_ledger`` value."""
    return {"entries": list(context.ledger), "usage_recorded": context.ledger_recorded}


def restore(context: _RuntimeContext, stored: Any) -> None:
    """Load a stored ledger into ``context`` (a resumed run)."""
    if not isinstance(stored, dict):
        return
    entries = stored.get("entries")
    if isinstance(entries, list):
        context.ledger = [dict(entry) for entry in entries if isinstance(entry, dict)]
    context.ledger_recorded = min(safe_int(stored.get("usage_recorded")), len(context.ledger))
