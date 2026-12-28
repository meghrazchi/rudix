"""Answer cache lookup (stage 4b) and store (after persistence) (1.2.0, R12-08, D6).

Lookup runs after the verified-answer shortcut, once the read phase has ended (one short
session computes the permission fingerprint, so no connection is held during the semantic
embedding call). Only a grounded question can hit (not blocked, not a scope inventory, not a
product-guidance answer). The key (``cache_keys``) carries the permission fingerprint,
so a cached answer is never served to a principal with different access, scope, or document
versions. Because the fingerprint is computed once, before retrieval, a hit's citations are
re-checked against the principal's current cite access (``cache_access``) before it is
served; a citation the principal may no longer cite turns the hit into a miss. A hit restores the answer, citations, and confidence, marks the run terminal
(rewrite, retrieval, rerank, and generation are skipped), and the verify stage still runs the
AI policy post-check on it. Persistence then records the turn as usual: usage with zero
model tokens and ``cache_hit``, trust metadata ``result_cache`` with the original answer's
time.

The store runs after the persistence commit, under the cache version the lookup read, so a
permission or configuration change in between orphans the value. Only a final grounded
answer is stored: never a refusal, a not-found answer, a low-confidence answer, an answer
whose verification or citation validation failed, an answer without citations, a run with a
degraded stage, or a run whose retrieved context was flagged by the injection scan.

After an exact miss, an identical question that is already being answered in this process is
waited for and its stored answer read (``single_flight.py``); it goes through the same
citation re-check as any other hit. The wait takes at most ``MAX_WAIT_SHARE`` of what is left of
the run's deadline, so it never uses up the time of the optional stages after it. The leading
run lets the others go as soon as its answer can no longer be stored.

Any cache failure is a miss; nothing here can fail the run.
"""

from __future__ import annotations

from app.application.chat.pipeline.cache_access import still_citable
from app.application.chat.pipeline.cache_keys import (
    answer_exact_key,
    answer_space_key,
    ensure_fingerprint,
    index_generation,
    record_cache_failure,
    settings_digest,
)
from app.application.chat.pipeline.cache_state import (
    AnswerCacheHit,
    AnswerCacheKind,
    AnswerCacheLookup,
)
from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.single_flight import lead, wait_for_leader
from app.application.chat.pipeline.stages.policies import remaining_seconds
from app.core.cache import OrgScope, cache_available
from app.core.config import settings
from app.core.logging import log_query_event
from app.core.metrics import record_chat_result_cache
from app.core.metrics_tokens import record_single_flight
from app.domains.chat.schemas.result_cache import ResultCacheRecord
from app.domains.chat.services.answer_cache import (
    CachedAnswer,
    find_semantic,
    read_answer,
    store_answer,
)
from app.domains.chat.services.query_embedding_cache import embed_query_cached

# The largest part of the remaining run deadline a follower spends waiting.
MAX_WAIT_SHARE = 0.25


def _wait_seconds(ctx: ChatContext) -> float:
    configured = settings.chat_answer_single_flight_wait_seconds
    remaining = remaining_seconds(ctx)
    return configured if remaining is None else min(configured, remaining * MAX_WAIT_SHARE)


def _grounded(ctx: ChatContext) -> bool:
    cfg = ctx.config
    return (
        not ctx.terminal
        and not cfg.blocked
        and cfg.answer_mode_result is not None
        and cfg.answer_mode_result.mode == "grounded"
        and not cfg.scope_inventory_requested
    )


class AnswerCacheStage:
    name = "answer_cache"
    runs_when_terminal = False
    optional = True

    async def run(self, ctx: ChatContext) -> None:
        if not settings.chat_answer_cache_enabled or not _grounded(ctx) or not cache_available():
            return
        try:
            await self._lookup(ctx)
        except Exception as exc:
            # A cache failure (fingerprint, index target, Redis) is a miss, never a failed run.
            ctx.cache.answer_lookup = None
            ctx.cache.release_flight()
            record_cache_failure(ctx, "answer", exc)

    async def _lookup(self, ctx: ChatContext) -> None:
        # After the read phase: no connection is held during the semantic embedding call.
        async with ctx.sessions.short() as db_session:
            fingerprint = await ensure_fingerprint(ctx, db_session)
        if fingerprint is None:
            record_chat_result_cache("answer", "skipped")
            return
        space_key = answer_space_key(
            fingerprint=fingerprint,
            generation=await index_generation(ctx),
            digest=settings_digest(ctx),
        )
        exact_key = answer_exact_key(space_key=space_key, question=ctx.question)
        scope = OrgScope(ctx.request.organization_id)
        version, entry = await read_answer(scope, exact_key)
        if version is None:
            return
        ctx.cache.answer_lookup = AnswerCacheLookup(
            version=version, exact_key=exact_key, space_key=space_key
        )
        kind: AnswerCacheKind = "exact"
        if entry is None and settings.chat_semantic_answer_cache_enabled:
            kind = "semantic"
            entry = await self._semantic(ctx, scope, space_key)
        if entry is None:
            kind = "exact"
            entry = await self._share(ctx, scope, version, exact_key)
        if entry is None:
            record_chat_result_cache("answer", "miss")
            return
        cache = "answer" if kind == "exact" else "semantic_answer"
        async with ctx.sessions.short() as db_session:
            citable = await still_citable(ctx, db_session, cache=cache, items=entry.citations)
        if not citable:
            # Access changed since the answer was stored: generate again and refresh it.
            return
        record_chat_result_cache(cache, "hit")
        await apply_hit(ctx, entry, kind)

    @staticmethod
    async def _share(
        ctx: ChatContext, scope: OrgScope, version: int, exact_key: str
    ) -> CachedAnswer | None:
        """Lead this question, or wait for the identical one that runs and read its answer."""
        if not settings.chat_answer_single_flight_enabled:
            return None
        organization_id = ctx.request.organization_id
        ctx.cache.flight = lead(organization_id, version, exact_key)
        if ctx.cache.flight is not None:
            return None
        ended = await wait_for_leader(
            organization_id,
            version,
            exact_key,
            timeout_seconds=_wait_seconds(ctx),
        )
        if not ended:
            record_single_flight("timeout")
            return None
        current, entry = await read_answer(scope, exact_key)
        # Another version: access or configuration changed meanwhile, so nothing is shared.
        shared = entry if current == version else None
        record_single_flight("shared" if shared is not None else "not_reusable")
        return shared

    @staticmethod
    async def _semantic(ctx: ChatContext, scope: OrgScope, space_key: str) -> CachedAnswer | None:
        lookup = ctx.cache.answer_lookup
        assert lookup is not None
        try:
            embedded = await embed_query_cached(
                ctx.deps.query_retrieval_service,
                organization_id=ctx.request.organization_id,
                question=ctx.question,
            )
        except Exception as exc:
            log_query_event(
                event="query.answer_cache.semantic_unavailable",
                organization_id=str(ctx.request.organization_id),
                user_id=str(ctx.request.user_id),
                error=exc.__class__.__name__,
            )
            return None
        lookup.question_vector = embedded.vector
        if not embedded.cache_hit:
            # Retrieval reuses the cached vector (0 tokens there); the call is counted here.
            ctx.ledger.record(
                "retrieve",
                None,
                ctx.deps.query_retrieval_service.embedding_model,
                embedded.prompt_tokens,
                0,
            )
        return await find_semantic(scope, space_key, embedded.vector)


async def apply_hit(ctx: ChatContext, entry: CachedAnswer, kind: AnswerCacheKind) -> None:
    gen = ctx.generation
    ver = ctx.verification
    gen.answer = entry.answer
    gen.citations = list(entry.citations)
    gen.not_found = False
    links = entry.sentence_links
    gen.sentence_links = tuple(links) if links is not None else None
    gen.llm_model = entry.llm_model
    gen.llm_provider = entry.llm_provider
    ver.confidence_score = entry.confidence_score
    ver.confidence_category = entry.confidence_category
    ver.confidence_explanation = entry.confidence_explanation
    ctx.retrieval.freshness_stale_count = entry.stale_source_count
    ctx.cache.answer_hit = AnswerCacheHit(kind=kind, original_generated_at=entry.generated_at)
    ctx.terminal = True
    await ctx.emit_step(
        "answer_cache",
        "Reusing a recent answer",
        "success",
        detail="Same question, same sources and access",
    )
    log_query_event(
        event="query.answer_cache.hit",
        organization_id=str(ctx.request.organization_id),
        user_id=str(ctx.request.user_id),
        kind=kind,
        citation_count=len(entry.citations),
    )


def capture_pre_policy_answer(ctx: ChatContext) -> None:
    """Keep the answer and citations before the AI policy post-check (verify stage)."""
    ctx.cache.pre_policy_answer = ctx.generation.answer
    ctx.cache.pre_policy_citations = list(ctx.generation.citations)


def _ruled_out(ctx: ChatContext) -> bool:
    """Whether the run's answer can no longer be stored, whatever its later stages do."""
    ver = ctx.verification
    injection = ctx.context_injection
    return bool(
        ctx.terminal
        or ctx.generation.not_found
        or ver.verification_failed
        or ver.citation_validation_failed
        or ctx.stage_degradations
        or ctx.degradations
        or (injection is not None and injection.flagged_count > 0)
        or (ctx.config.topic_guard is not None and ctx.config.topic_guard.unchecked)
    )


def release_uncacheable_flight(ctx: ChatContext, *, answer_final: bool) -> None:
    """After a stage: let the waiting runs go once this run has nothing to share."""
    if ctx.cache.flight is not None and (_ruled_out(ctx) or (answer_final and not _cacheable(ctx))):
        ctx.cache.release_flight()


def _cacheable(ctx: ChatContext) -> bool:
    gen = ctx.generation
    ver = ctx.verification
    return (
        not _ruled_out(ctx)
        and gen.answer_block_ran
        and ctx.cache.pre_policy_answer is not None
        and bool(ctx.cache.pre_policy_citations)
        and ver.confidence_category != "low"
        and ver.confidence_explanation is not None
        and not ver.ai_policy_result.blocked
    )


async def store_answer_in_cache(ctx: ChatContext) -> None:
    """Store the run's final answer after the persistence commit, when it qualifies.

    Runs after the commit, so a failure is logged and counted, never raised."""
    try:
        await _store_answer(ctx)
    except Exception as exc:
        record_cache_failure(ctx, "answer", exc)


async def _store_answer(ctx: ChatContext) -> None:
    lookup = ctx.cache.answer_lookup
    message = ctx.persist.assistant_message
    if lookup is None or ctx.cache.answer_hit is not None or message is None:
        return
    if not _cacheable(ctx):
        record_chat_result_cache("answer", "not_cacheable")
        return
    gen = ctx.generation
    ver = ctx.verification
    assert ctx.cache.pre_policy_answer is not None and ver.confidence_explanation is not None
    entry = CachedAnswer(
        answer=ctx.cache.pre_policy_answer,
        citations=ctx.cache.pre_policy_citations,
        confidence_score=ver.confidence_score,
        confidence_category=ver.confidence_category,
        confidence_explanation=ver.confidence_explanation,
        llm_model=gen.llm_model,
        llm_provider=gen.llm_provider,
        stale_source_count=ctx.retrieval.freshness_stale_count,
        generated_at=message.created_at,
        sentence_links=list(gen.sentence_links) if gen.sentence_links is not None else None,
    )
    semantic = settings.chat_semantic_answer_cache_enabled and lookup.question_vector is not None
    await store_answer(
        OrgScope(ctx.request.organization_id),
        version=lookup.version,
        key=lookup.exact_key,
        answer=entry,
        space_key=lookup.space_key if semantic else None,
        vector=lookup.question_vector if semantic else None,
    )
    record_chat_result_cache("answer", "stored")


def result_cache_record(ctx: ChatContext) -> ResultCacheRecord | None:
    """Trust metadata ``result_cache``; ``None`` when no cache served the run."""
    state = ctx.cache
    hit = state.answer_hit
    if hit is None and not state.rewrite_hit and not state.retrieval_hit:
        return None
    return ResultCacheRecord(
        answer_served_from_cache=hit is not None,
        answer_cache_kind=hit.kind if hit is not None else None,
        original_generated_at=hit.original_generated_at if hit is not None else None,
        rewrite_cache_hit=state.rewrite_hit,
        retrieval_cache_hit=state.retrieval_hit,
    )
