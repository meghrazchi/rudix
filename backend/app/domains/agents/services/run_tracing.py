"""One Langfuse trace per agent run (1.3.0, R13-07).

When a run ends (completed, failed, or cancelled) its usage ledger becomes one trace named
``agent.run``: a generation per model call (model, tokens, cached tokens, cost, stop reason)
and a span per tool step (tool, duration, outcome, result size, cache hit). The per-call
``llm.*`` traces of the provider layer (``trace_llm_call``, R11-10) stay as they are and
carry the same ``request_id``.

The trace holds metadata only: no objective, question, tool arguments, tool results, or
document text, whatever the Langfuse redaction mode is. The user is hashed. It follows the
rules of the other traces: the platform project when Langfuse is on and
``LANGFUSE_TRACE_MODEL_CALLS`` is on, the organization's own project when configured, each
sampled by its own rate. Tracing never raises into the run.
"""

from __future__ import annotations

import logging
from typing import Any
from uuid import UUID

from app.domains.agents.services.runtime_context import _RuntimeContext
from app.domains.agents.services.usage_ledger import KIND_TOOL

_logger = logging.getLogger("observability.agent_runs")


def trace_agent_run(
    *,
    organization_id: UUID,
    user_id: UUID | None,
    run_id: UUID,
    request_id: str | None,
    status: str,
    context: _RuntimeContext,
    runtime_ms: int | None,
    error_code: str | None,
) -> None:
    """Emit the run trace to every Langfuse target that samples it; never raises."""
    try:
        _emit(
            organization_id=organization_id,
            user_id=user_id,
            run_id=run_id,
            request_id=request_id,
            status=status,
            context=context,
            runtime_ms=runtime_ms,
            error_code=error_code,
        )
    except Exception as exc:
        _logger.debug("agent_run.trace_failed error=%s", exc.__class__.__name__)


def _emit(
    *,
    organization_id: UUID,
    user_id: UUID | None,
    run_id: UUID,
    request_id: str | None,
    status: str,
    context: _RuntimeContext,
    runtime_ms: int | None,
    error_code: str | None,
) -> None:
    from app.core import langfuse_tracer
    from app.core.config import settings
    from app.core.langfuse_org_pool import org_langfuse_pool

    targets: list[Any] = []
    client = langfuse_tracer.platform_client()
    if (
        client is not None
        and settings.langfuse_trace_model_calls
        and langfuse_tracer.should_sample(settings.langfuse_sample_rate)
    ):
        targets.append(client)
    org_target = org_langfuse_pool.get(str(organization_id))
    if org_target is not None and langfuse_tracer.should_sample(org_target.sample_rate):
        targets.append(org_target.client)
    for target in targets:
        _send(
            target,
            organization_id=organization_id,
            user_id=user_id,
            run_id=run_id,
            request_id=request_id,
            status=status,
            context=context,
            runtime_ms=runtime_ms,
            error_code=error_code,
        )


def _send(
    client: Any,
    *,
    organization_id: UUID,
    user_id: UUID | None,
    run_id: UUID,
    request_id: str | None,
    status: str,
    context: _RuntimeContext,
    runtime_ms: int | None,
    error_code: str | None,
) -> None:
    from app.core import langfuse_tracer
    from app.core.config import settings

    tags = [
        settings.environment.value,
        f"org:{organization_id}",
        f"status:{status}",
        f"mode:{context.mode.value}",
    ]
    if context.budget_reached:
        tags.append(f"budget:{context.budget_reached}")
    trace = client.trace(
        name="agent.run",
        user_id=langfuse_tracer.hash_user_id(str(user_id)) if user_id is not None else None,
        metadata={
            "run_id": str(run_id),
            "organization_id": str(organization_id),
            "request_id": request_id,
            "status": status,
            "mode": context.mode.value,
            "steps_executed": context.steps_executed,
            "tool_calls_executed": context.tool_calls_executed,
            "model_calls": context.model_calls,
            "total_tokens": context.total_tokens,
            "total_cost_usd": str(context.total_cost_usd),
            "budget_reached": context.budget_reached,
            "error_code": error_code,
            "runtime_ms": runtime_ms,
            "environment": settings.environment.value,
            "release_version": settings.api_version,
        },
        tags=tags,
    )
    for entry in context.ledger:
        if entry.get("kind") == KIND_TOOL:
            _tool_span(trace, entry)
        else:
            _generation(trace, entry)


def _tool_span(trace: Any, entry: dict[str, Any]) -> None:
    span = trace.span(
        name=f"agent.tool.{entry.get('name')}",
        metadata={
            key: entry.get(key)
            for key in (
                "sequence",
                "outcome",
                "duration_ms",
                "result_bytes",
                "cache_hit",
                "total_tokens",
                "cost_usd",
            )
        },
        level="DEFAULT" if entry.get("outcome") == "success" else "WARNING",
    )
    span.end()


def _generation(trace: Any, entry: dict[str, Any]) -> None:
    generation = trace.generation(
        name=f"agent.{entry.get('kind')}",
        model=entry.get("model"),
        usage={
            "input": entry.get("input_tokens", 0),
            "output": entry.get("output_tokens", 0),
            "total": entry.get("total_tokens", 0),
            "unit": "TOKENS",
        },
        metadata={
            key: entry.get(key)
            for key in (
                "sequence",
                "cached_tokens",
                "cost_usd",
                "stop_reason",
                "duration_ms",
                "tool_calls_requested",
            )
        },
    )
    generation.end()
