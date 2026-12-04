"""Where the provider layer traces model calls (1.1.0, R11-10).

- Chat: ``ResilientChatProvider`` (every chat provider sits behind it) calls
  ``trace_chat_call`` once per completion or stream, with the credential source the routed
  provider resolved (``PreparedCall``).
- Embeddings: the adapters' ``embed`` is wrapped by ``traced_embedding``; a routed embedding
  provider names the credential source and organization around the delegated call
  (``credential_source_scope``).

The organization comes from the routed provider when it bound one, else the tenant context.
Before the call, the organization's own Langfuse project is loaded when one is configured
(``org_langfuse_pool.warm``).
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from time import perf_counter
from typing import Any, TypeVar
from uuid import UUID

from app.core.langfuse_org_pool import org_langfuse_pool
from app.core.llm_call_context import current_call_organization
from app.core.llm_call_tracing import build_llm_call_trace, trace_llm_call
from app.db.tenant_context import get_current_tenant_id
from app.domains.ai.providers.protocols import EmbeddingRequest, EmbeddingResponse

_Self = TypeVar("_Self")


def call_organization(bound: UUID | str | None = None) -> str | None:
    """The organization of the call in flight: bound by a routed provider, else the tenant."""
    if bound is not None:
        return str(bound)
    routed = current_call_organization()
    if routed is not None:
        return routed
    tenant = get_current_tenant_id()
    return str(tenant) if tenant is not None else None


async def prepare_call_tracing(organization_id: str | None) -> None:
    await org_langfuse_pool.warm(organization_id)


def elapsed_ms(started: float) -> int:
    return int((perf_counter() - started) * 1000)


def trace_chat_call(
    *,
    provider: str,
    model: str,
    organization_id: str | None,
    credential_source: str,
    started: float,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    error: BaseException | None = None,
) -> None:
    trace_llm_call(
        build_llm_call_trace(
            operation="chat",
            provider=provider,
            model=model,
            organization_id=organization_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cached_input_tokens=cached_input_tokens,
            latency_ms=elapsed_ms(started),
            error=error,
            credential_source=credential_source,
        )
    )


EmbedFn = Callable[[_Self, EmbeddingRequest], Awaitable[EmbeddingResponse]]


def traced_embedding(provider: str) -> Callable[[EmbedFn[_Self]], EmbedFn[_Self]]:
    """Trace every ``embed`` call of an embedding adapter for ``provider``."""

    def decorator(embed: EmbedFn[_Self]) -> EmbedFn[_Self]:
        @functools.wraps(embed)
        async def wrapper(self: _Self, request: EmbeddingRequest) -> EmbeddingResponse:
            organization_id = call_organization()
            await prepare_call_tracing(organization_id)
            model = request.model or str(getattr(self, "_model_name", "") or "")
            started = perf_counter()
            try:
                response = await embed(self, request)
            except Exception as exc:
                _trace_embedding(provider, model, organization_id, started, error=exc)
                raise
            _trace_embedding(
                provider,
                response.model or model,
                organization_id,
                started,
                input_tokens=response.prompt_tokens,
            )
            return response

        return wrapper

    return decorator


def _trace_embedding(
    provider: str,
    model: str,
    organization_id: str | None,
    started: float,
    *,
    input_tokens: int = 0,
    error: BaseException | None = None,
) -> None:
    trace_llm_call(
        build_llm_call_trace(
            operation="embedding",
            provider=provider,
            model=model,
            organization_id=organization_id,
            input_tokens=input_tokens,
            latency_ms=elapsed_ms(started),
            error=error,
        )
    )


def usage_from_chunk(totals: dict[str, int], chunk: Any) -> None:
    """Keep the last reported usage of a stream (``None`` fields are not reported)."""
    for field, name in (
        ("prompt_tokens", "input"),
        ("completion_tokens", "output"),
        ("cached_prompt_tokens", "cached"),
    ):
        value = getattr(chunk, field, None)
        if isinstance(value, int):
            totals[name] = value
