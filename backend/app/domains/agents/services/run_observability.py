"""Metrics and trace of a run that ended (1.3.0, R13-07).

``observe_run_end`` is called by the terminal transitions (completed, failed, cancelled):
it counts the run (``rudix_agent_runs_total``), observes its tokens
(``rudix_agent_run_tokens``), counts the budget that ended it
(``rudix_agent_budget_exhausted_total``), and emits the run's Langfuse trace.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.core.metrics import record_agent_run
from app.core.metrics_agent_runs import record_agent_budget_exhausted, record_agent_run_tokens
from app.domains.agents.services.run_tracing import trace_agent_run
from app.domains.agents.services.runtime_context import _RuntimeContext
from app.domains.agents.services.tool_loop_budget import BUDGET_MESSAGES

_KIND_BY_MESSAGE = {message: kind for kind, message in BUDGET_MESSAGES.items()}
UNKNOWN_BUDGET = "unknown"


def failure_budget_kind(code: str, message: str, details: dict[str, Any]) -> str | None:
    """The budget a ``budget_exceeded`` failure names: ``details.budget`` (``tool_loop``),
    else the budget of the message (``plan`` runs)."""
    if code != "budget_exceeded":
        return None
    named = details.get("budget")
    if isinstance(named, str) and named:
        return named
    return _KIND_BY_MESSAGE.get(message, UNKNOWN_BUDGET)


def observe_run_end(
    *,
    organization_id: UUID,
    user_id: UUID | None,
    run_id: UUID,
    request_id: str | None,
    status: str,
    context: _RuntimeContext,
    runtime_ms: int | None,
    error_code: str | None = None,
    budget_kind: str | None = None,
) -> None:
    record_agent_run(status)
    record_agent_run_tokens(status, context.total_tokens)
    kind = budget_kind or context.budget_reached
    if kind is not None:
        record_agent_budget_exhausted(kind)
    trace_agent_run(
        organization_id=organization_id,
        user_id=user_id,
        run_id=run_id,
        request_id=request_id,
        status=status,
        context=context,
        runtime_ms=runtime_ms,
        error_code=error_code,
    )
