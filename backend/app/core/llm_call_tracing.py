"""One trace per model call (1.1.0, R11-10; cross-release contract ``trace_llm_call``).

The provider layer calls ``trace_llm_call`` once for every chat completion (the resilience
wrapper every chat provider sits behind) and every embedding request (the embedding
adapters), whatever the caller: chat generation, auxiliary stages, rerank, embeddings, graph
extraction, agent tools, evaluation judge, diagnostics. A trace carries only metadata:

organization, hashed user, provider, model, task type, credential source, input, output and
cached input tokens, cost (``pricing``), latency, a safe error code, and (R14-04) the document
id when the calls are made for one document (graph extraction). Never a prompt, an answer,
document text, or a key.

Each trace:

1. counts ``rudix_llm_calls_total{provider,task_type,credential_source,outcome}`` (no
   organization label: cardinality);
2. adds the call to the open usage ledger (``llm_call_context``);
3. goes to the platform Langfuse project, tagged with the organization, when Langfuse is on
   and ``LANGFUSE_TRACE_MODEL_CALLS`` is on (sampled at ``LANGFUSE_SAMPLE_RATE``);
4. goes to the organization's own Langfuse project when the owner configured one
   (``langfuse_org_pool``; sampled at the stricter of both rates).

Tracing never raises into the model call.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

import structlog
from prometheus_client import Counter

from app.core.llm_call_context import (
    current_call_collector,
    current_credential_source,
    current_llm_scope,
    current_usage_ledger,
)
from app.core.metrics import registry

_logger = logging.getLogger("observability.llm_calls")

# R12-03: ``rerank`` is a call of a dedicated reranker (hosted API or cross-encoder).
CallOperation = Literal["chat", "embedding", "rerank"]

LLM_CALLS_TOTAL = Counter(
    "rudix_llm_calls_total",
    "Model calls by provider, task type, credential source (organization or platform key), "
    "and outcome (success, error)",
    ["provider", "task_type", "credential_source", "outcome"],
    registry=registry,
)

_CAMEL = re.compile(r"(?<!^)(?=[A-Z])")


@dataclass(frozen=True)
class LLMCallTrace:
    """One model call. ``user_id`` is hashed before it leaves the process."""

    operation: CallOperation
    provider: str
    model: str
    task_type: str
    credential_source: str
    organization_id: str | None = None
    user_id: str | None = None
    request_id: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cached_input_tokens: int = 0
    cost_usd: Decimal | None = None
    latency_ms: int = 0
    error_code: str | None = None
    document_id: str | None = None
    evaluation_run_id: str | None = None
    run_item_id: str | None = None

    @property
    def outcome(self) -> str:
        return "error" if self.error_code else "success"


def error_code_for(exc: BaseException) -> str:
    """A safe code for a failed call: the exception class in snake case, never its message."""
    name = type(exc).__name__
    if name.endswith("Error") and len(name) > len("Error"):
        name = name[: -len("Error")]
    return _CAMEL.sub("_", name).lower()[:64]


def _request_id() -> str | None:
    value = structlog.contextvars.get_contextvars().get("request_id")
    return value if isinstance(value, str) else None


def build_llm_call_trace(
    *,
    operation: CallOperation,
    provider: str,
    model: str,
    organization_id: UUID | str | None,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    latency_ms: int = 0,
    error: BaseException | None = None,
    credential_source: str | None = None,
) -> LLMCallTrace:
    """A trace for one call, with the task, user, and cost from the calling context."""
    from app.domains.ai.pricing import estimate_cost

    scope = current_llm_scope()
    collector = current_call_collector()
    cost: Decimal | None = None
    if error is None:
        cost = estimate_cost(
            provider,
            model,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            kind=operation,
            cost_metadata=scope.cost_metadata,
        )
    return LLMCallTrace(
        operation=operation,
        provider=provider,
        model=model,
        task_type=scope.task_type or operation,
        credential_source=credential_source or current_credential_source(),
        organization_id=str(organization_id) if organization_id is not None else None,
        user_id=scope.user_id,
        request_id=_request_id(),
        input_tokens=max(0, input_tokens),
        output_tokens=max(0, output_tokens),
        cached_input_tokens=max(0, cached_input_tokens),
        cost_usd=cost,
        latency_ms=max(0, latency_ms),
        error_code=error_code_for(error) if error is not None else None,
        document_id=scope.document_id,
        evaluation_run_id=collector.evaluation_run_id if collector else None,
        run_item_id=collector.run_item_id if collector else None,
    )


def trace_llm_call(trace: LLMCallTrace) -> None:
    """Count, ledger, and emit one model call; never raises."""
    try:
        LLM_CALLS_TOTAL.labels(
            provider=trace.provider,
            task_type=trace.task_type,
            credential_source=trace.credential_source,
            outcome=trace.outcome,
        ).inc()
        ledger = current_usage_ledger()
        if ledger is not None:
            ledger.record(trace.credential_source, trace.cached_input_tokens)
        collector = current_call_collector()
        if collector is not None:
            collector.calls.append(trace)
        _emit(trace)
    except Exception as exc:
        _logger.debug("llm_call.trace_failed error=%s", exc.__class__.__name__)


def _emit(trace: LLMCallTrace) -> None:
    from app.core import langfuse_tracer
    from app.core.config import settings
    from app.core.langfuse_org_pool import org_langfuse_pool

    if settings.langfuse_trace_model_calls:
        client = langfuse_tracer.platform_client()
        if client is not None and langfuse_tracer.should_sample(settings.langfuse_sample_rate):
            _send(client, trace)
    if trace.organization_id is None:
        return
    target = org_langfuse_pool.get(trace.organization_id)
    if target is not None and langfuse_tracer.should_sample(target.sample_rate):
        _send(target.client, trace)


def _send(client: Any, trace: LLMCallTrace) -> None:
    from app.core import langfuse_tracer
    from app.core.config import settings

    tags = [
        settings.environment.value,
        f"task:{trace.task_type}",
        f"provider:{trace.provider}",
        f"model:{trace.model}",
        f"credential_source:{trace.credential_source}",
    ]
    if trace.organization_id is not None:
        tags.append(f"org:{trace.organization_id}")
    if trace.error_code:
        tags.append("error")
    metadata: dict[str, object] = {
        "organization_id": trace.organization_id,
        "request_id": trace.request_id,
        "provider": trace.provider,
        "task_type": trace.task_type,
        "credential_source": trace.credential_source,
        "cached_input_tokens": trace.cached_input_tokens,
        "cost_usd": str(trace.cost_usd) if trace.cost_usd is not None else None,
        "latency_ms": trace.latency_ms,
        "error_code": trace.error_code,
        "document_id": trace.document_id,
        "environment": settings.environment.value,
        "release_version": settings.api_version,
    }
    link: dict[str, object] = {}
    if trace.evaluation_run_id is not None:
        # R18-08: the calls of one evaluation run group into one session, one item each.
        link["session_id"] = f"evaluation-run:{trace.evaluation_run_id}"
        metadata["evaluation_run_id"] = trace.evaluation_run_id
        metadata["evaluation_run_item_id"] = trace.run_item_id
    span = client.trace(
        **link,
        name=f"llm.{trace.task_type}",
        user_id=langfuse_tracer.hash_user_id(trace.user_id) if trace.user_id else None,
        metadata=metadata,
        tags=tags,
    )
    usage: dict[str, object] = {
        "input": trace.input_tokens,
        "output": trace.output_tokens,
        "total": trace.input_tokens + trace.output_tokens,
        "unit": "TOKENS",
    }
    generation = span.generation(
        name=f"llm.{trace.operation}",
        model=trace.model,
        usage=usage,
        metadata=metadata,
        level="ERROR" if trace.error_code else "DEFAULT",
    )
    generation.end()
