"""Rewrite-result cache of the chat pipeline (1.2.0, R12-08).

The query rewriter's parsed output is cached in the application cache under the
organization scope (the organization id and its cache version are part of every key),
namespace ``query_rewrite``. The key is the SHA-256 of the rewrite provider and model, the
rewrite prompt digest (``REWRITE_PROMPT_DIGEST``), the profile switches, the effective
sub-query cap (the service default when the call passes none), a digest of the resolved
utility profile (sampling, limits, version), and the normalized question, so no question text appears in a key
and a change of model, prompt, or profile never reuses an old result. Only a result the
model produced is stored; a fallback (provider or parse failure) never is.

A hit costs no provider call: the result carries ``cache_hit=True`` and no usage, so the
ledger records nothing for the rewrite stage. ``CHAT_REWRITE_CACHE_ENABLED=false``,
``CACHE_ENABLED=false``, or any Redis failure calls the rewriter as before.
"""

from __future__ import annotations

import hashlib
from typing import Final, Protocol
from uuid import UUID

from pydantic import BaseModel, TypeAdapter

from app.core.cache import OrgScope
from app.core.cache_batch import read_many, write_many
from app.core.config import settings
from app.core.metrics import record_chat_result_cache
from app.core.question_normalization import normalise_question
from app.domains.ai.profile.schemas import ResolvedTaskProfile
from app.domains.chat.services.aux_llm import resolve_aux_route
from app.domains.chat.services.query_rewriting_service import (
    REWRITE_PROMPT_DIGEST,
    QueryRewritingResult,
)

NAMESPACE_QUERY_REWRITE: Final = "query_rewrite"
_DECOMPOSE_OR_REWRITE: Final = frozenset({"rewrite", "decompose"})


class CachedRewrite(BaseModel):
    strategy: str
    primary_query: str
    sub_queries: list[str]
    provider_key: str
    model_name: str


_ADAPTER: Final = TypeAdapter(CachedRewrite)


class QueryRewriter(Protocol):
    async def rewrite(
        self,
        question: str,
        *,
        profile_rewriting_enabled: bool = True,
        profile_decomposition_enabled: bool = True,
        max_sub_queries: int | None = None,
        resolved_profile: ResolvedTaskProfile | None = None,
    ) -> QueryRewritingResult: ...


def query_rewrite_key(
    *,
    provider_key: str,
    model_name: str,
    rewriting_enabled: bool,
    decomposition_enabled: bool,
    max_sub_queries: int | None,
    question: str,
    profile_digest: str = "",
) -> str:
    material = "|".join(
        (
            provider_key,
            model_name,
            REWRITE_PROMPT_DIGEST,
            str(int(rewriting_enabled)),
            str(int(decomposition_enabled)),
            str(max_sub_queries),
            profile_digest,
            normalise_question(question),
        )
    )
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _effective_max_sub_queries(service: QueryRewriter, max_sub_queries: int | None) -> int:
    """The cap the rewriter really applies: the call's, else the service default."""
    if max_sub_queries:
        return max_sub_queries
    default = getattr(service, "default_max_sub_queries", None)
    return default if isinstance(default, int) else settings.query_rewriting_max_sub_queries


def _profile_digest(profile: ResolvedTaskProfile | None) -> str:
    """Digest of the resolved utility profile (model, sampling, limits, version)."""
    if profile is None:
        return ""
    material = profile.model_dump_json(exclude={"cost_metadata"})
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _from_cache(question: str, cached: CachedRewrite) -> QueryRewritingResult:
    strategy = cached.strategy
    primary_query = question if strategy == "original" else cached.primary_query
    sub_queries = list(cached.sub_queries)
    return QueryRewritingResult(
        original_query=question,
        primary_query=primary_query,
        sub_queries=sub_queries,
        strategy=strategy,
        rewriting_applied=strategy in _DECOMPOSE_OR_REWRITE and primary_query != question,
        decomposition_applied=strategy == "decompose" and bool(sub_queries),
        provider_key=cached.provider_key,
        model_name=cached.model_name,
        cache_hit=True,
    )


async def rewrite_cached(
    service: QueryRewriter,
    *,
    organization_id: UUID,
    question: str,
    profile_rewriting_enabled: bool,
    profile_decomposition_enabled: bool,
    max_sub_queries: int | None,
    resolved_profile: ResolvedTaskProfile | None,
) -> QueryRewritingResult:
    """The cached rewrite of ``question``, or the rewriter's result (stored when cacheable)."""

    async def call() -> QueryRewritingResult:
        return await service.rewrite(
            question,
            profile_rewriting_enabled=profile_rewriting_enabled,
            profile_decomposition_enabled=profile_decomposition_enabled,
            max_sub_queries=max_sub_queries,
            resolved_profile=resolved_profile,
        )

    if not settings.chat_rewrite_cache_enabled:
        return await call()
    route = resolve_aux_route(resolved_profile)
    key = query_rewrite_key(
        provider_key=route.reported_provider_key,
        model_name=route.model_name,
        rewriting_enabled=profile_rewriting_enabled,
        decomposition_enabled=profile_decomposition_enabled,
        max_sub_queries=_effective_max_sub_queries(service, max_sub_queries),
        question=question,
        profile_digest=_profile_digest(resolved_profile),
    )
    scope = OrgScope(organization_id)
    version, hits = await read_many(
        scope=scope, namespace=NAMESPACE_QUERY_REWRITE, key_ids=[key], adapter=_ADAPTER
    )
    if version is None:
        # Cache off or Redis unavailable: not a miss, the rewriter just runs.
        return await call()
    cached = hits.get(key)
    if cached is not None:
        record_chat_result_cache("rewrite", "hit")
        return _from_cache(question, cached)
    record_chat_result_cache("rewrite", "miss")
    result = await call()
    if result.from_model:
        record_chat_result_cache("rewrite", "stored")
        await write_many(
            scope=scope,
            version=version,
            namespace=NAMESPACE_QUERY_REWRITE,
            values={
                key: CachedRewrite(
                    strategy=result.strategy,
                    primary_query=result.primary_query,
                    sub_queries=list(result.sub_queries),
                    provider_key=result.provider_key,
                    model_name=result.model_name,
                )
            },
            ttl=settings.chat_rewrite_cache_ttl_seconds,
            adapter=_ADAPTER,
        )
    return result
