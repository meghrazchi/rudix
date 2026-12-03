"""Dedicated reranker calls with an organization-scoped score cache (1.2.0, R12-03).

``score_with_dedicated_reranker`` scores candidates with the ``api`` or ``local`` adapter.
A cross-encoder scores each (query, chunk) pair on its own, so scores are cached per
candidate: organization scope (the organization id and its cache version are part of every
key), namespace ``rerank_score``, key ``sha256(adapter | model | sha256(endpoint) |
sha256(query) | chunk id | sha256(chunk text))``. The endpoint keeps a switch between the
platform URL and the organization key's own URL from reusing the other endpoint's scores. A
changed chunk has a new hash, so no explicit invalidation is needed; the TTL is
``RERANK_SCORE_CACHE_TTL_SECONDS``. Only missing candidates go to the provider. A successful
call with an organization key that returns one score per candidate records the key's use
(``last_used_at``).

Any failure returns ``scores=None`` with a safe reason (an exception class name or a fixed
code); the caller then keeps the vector order, as for the listwise reranker. Neither the
query nor chunk text is logged or put into a key.
"""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from time import perf_counter
from typing import Final
from uuid import UUID

from pydantic import TypeAdapter

from app.core.cache import OrgScope
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.llm_call_tracing import build_llm_call_trace, trace_llm_call
from app.core.logging import get_logger
from app.domains.ai.pricing import estimate_cost
from app.domains.ai.providers.errors import ProviderAuthenticationError, ProviderError
from app.domains.ai.providers.protocols import RerankRequest
from app.domains.ai.providers.rerank.factory import (
    RerankRoute,
    build_rerank_route,
    report_auth_failure,
    report_success,
)
from app.domains.chat.services.aux_llm import AuxCallUsage

logger = get_logger("chat.rerank.dedicated")

NAMESPACE_RERANK_SCORE: Final = "rerank_score"
DEDICATED_ADAPTERS: Final = frozenset({"api", "local"})
_SCORE_ADAPTER: Final = TypeAdapter(float)

RouteBuilder = Callable[..., Awaitable[RerankRoute]]


@dataclass(frozen=True)
class DedicatedRerankOutcome:
    """Scores by candidate key, or ``None`` with ``fallback_reason`` when reranking failed."""

    scores: dict[str, float] | None
    provider_key: str | None
    model_name: str | None
    fallback_reason: str | None = None
    cache_hits: int = 0
    called_provider: bool = False
    prompt_tokens: int = 0
    usage: AuxCallUsage | None = None


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def rerank_score_key(
    *, adapter: str, model: str, endpoint: str, query: str, chunk_id: str, text: str
) -> str:
    """The cache key id of one candidate's score (no text, no query, no URL)."""
    material = f"{adapter}|{model}|{_sha256(endpoint)}|{_sha256(query)}|{chunk_id}|{_sha256(text)}"
    return _sha256(material)


def _failure(
    reason: str, route: RerankRoute | None, *, cache_hits: int = 0, called_provider: bool = False
) -> DedicatedRerankOutcome:
    return DedicatedRerankOutcome(
        scores=None,
        provider_key=route.provider_key if route is not None else None,
        model_name=route.model_name if route is not None else None,
        fallback_reason=reason,
        cache_hits=cache_hits,
        called_provider=called_provider,
    )


def _trace(
    route: RerankRoute,
    organization_id: UUID,
    started: float,
    *,
    tokens: int = 0,
    error: BaseException | None = None,
) -> None:
    trace_llm_call(
        build_llm_call_trace(
            operation="rerank",
            provider=route.provider_key,
            model=route.model_name,
            organization_id=organization_id,
            input_tokens=tokens,
            latency_ms=int((perf_counter() - started) * 1000),
            error=error,
            credential_source=route.credential_source.value,
        )
    )


async def score_with_dedicated_reranker(
    *,
    query: str,
    candidates: Sequence[tuple[str, str]],
    adapter: str,
    model_name: str,
    organization_id: UUID,
    timeout_seconds: float | None,
    route_builder: RouteBuilder | None = None,
) -> DedicatedRerankOutcome:
    """Score ``(key, text)`` candidates; texts are already truncated by the caller."""
    builder = route_builder or build_rerank_route
    try:
        route = await builder(adapter, organization_id=organization_id, model_name=model_name)
    except ProviderError as exc:
        reason = getattr(exc, "code", None) or type(exc).__name__
        logger.warning(
            "rerank.dedicated.route_unavailable",
            adapter=adapter,
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        return _failure(str(reason), None)

    scope = OrgScope(organization_id)
    keys = {
        key: rerank_score_key(
            adapter=adapter,
            model=route.model_name,
            endpoint=route.endpoint,
            query=query,
            chunk_id=key,
            text=text,
        )
        for key, text in candidates
    }
    cache_on = settings.rerank_score_cache_enabled
    version: int | None = None
    cached: dict[str, float] = {}
    if cache_on:
        version, cached = await read_many(
            scope=scope,
            namespace=NAMESPACE_RERANK_SCORE,
            key_ids=keys.values(),
            adapter=_SCORE_ADAPTER,
        )
    scores = {key: cached[cache_key] for key, cache_key in keys.items() if cache_key in cached}
    missing = [(key, text) for key, text in candidates if key not in scores]
    hits = len(scores)
    if not missing:
        return DedicatedRerankOutcome(
            scores=scores,
            provider_key=route.provider_key,
            model_name=route.model_name,
            cache_hits=hits,
        )

    started = perf_counter()
    request = RerankRequest(query=query, documents=[text for _, text in missing])
    try:
        with llm_task("rerank"):
            response = await asyncio.wait_for(route.provider.rerank(request), timeout_seconds)
    except Exception as exc:
        _trace(route, organization_id, started, error=exc)
        if isinstance(exc, ProviderAuthenticationError):
            await report_auth_failure(organization_id, route)
        logger.warning(
            "rerank.dedicated.failed",
            adapter=adapter,
            provider=route.provider_key,
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
        reason = "timeout" if isinstance(exc, TimeoutError) else type(exc).__name__
        return _failure(reason, route, cache_hits=hits, called_provider=True)
    _trace(route, organization_id, started, tokens=response.prompt_tokens)
    if len(response.scores) != len(missing):
        return _failure(
            "InvalidProviderResponseError", route, cache_hits=hits, called_provider=True
        )
    # Only an accepted response counts as a use of the organization key.
    await report_success(organization_id, route)

    fresh = {key: score for (key, _), score in zip(missing, response.scores, strict=True)}
    scores.update(fresh)
    if cache_on:
        await write_many(
            scope=scope,
            version=version,
            namespace=NAMESPACE_RERANK_SCORE,
            values={keys[key]: score for key, score in fresh.items()},
            ttl=settings.rerank_score_cache_ttl_seconds,
            adapter=_SCORE_ADAPTER,
        )
    usage = AuxCallUsage(
        provider_key=route.provider_key,
        model_name=route.model_name,
        prompt_tokens=response.prompt_tokens,
        cost_usd=estimate_cost(
            route.provider_key, route.model_name, input_tokens=response.prompt_tokens, kind="rerank"
        ),
    )
    return DedicatedRerankOutcome(
        scores=scores,
        provider_key=route.provider_key,
        model_name=route.model_name,
        cache_hits=hits,
        called_provider=True,
        prompt_tokens=response.prompt_tokens,
        usage=usage,
    )
