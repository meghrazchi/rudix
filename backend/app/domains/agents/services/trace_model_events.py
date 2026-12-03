"""Model-call events of the run trace replay (1.3.0, R13-07).

The replay (F174) lists the steps, tool calls, and approvals of a run in order. A
``tool_loop`` run also decides between tool calls: each of its model calls and its final
answer comes from the run's usage ledger as a ``model_call`` event with the model, tokens,
cached tokens, cost, stop reason, and how many tool calls it asked for. The events carry
counts and names only, so no redaction policy hides them and they never hold a prompt or an
answer.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from app.domains.agents.services.usage_ledger import KIND_MODEL, KIND_TOOL

_FIELDS = (
    "sequence",
    "model",
    "input_tokens",
    "output_tokens",
    "cached_tokens",
    "cost_usd",
    "stop_reason",
    "duration_ms",
    "tool_calls_requested",
    "outcome",
)


def _timestamp(value: Any, fallback: datetime) -> datetime:
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return fallback
        # Sorted with the run's rows: the same naive or aware kind as ``fallback``.
        if fallback.tzinfo is None and parsed.tzinfo is not None:
            return parsed.astimezone(UTC).replace(tzinfo=None)
        return parsed
    return fallback


def model_call_events(run: Any, fallback: datetime) -> list[tuple[datetime, dict[str, Any]]]:
    """``(time, event)`` of every model call and final answer in the run's ledger."""
    stored = getattr(run, "usage_ledger_json", None)
    entries = stored.get("entries") if isinstance(stored, dict) else None
    if not isinstance(entries, list):
        return []
    events: list[tuple[datetime, dict[str, Any]]] = []
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("kind") == KIND_TOOL:
            continue
        moment = _timestamp(entry.get("at"), fallback)
        data = {key: entry.get(key) for key in _FIELDS if key in entry}
        data["kind"] = entry.get("kind", KIND_MODEL)
        events.append(
            (
                moment,
                {
                    "event_type": "model_call",
                    "run_id": str(run.id),
                    "timestamp": moment.isoformat(),
                    "data": data,
                },
            )
        )
    return events
