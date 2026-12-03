"""Rewrite and retrieval caches, cache keys, and the query-embedding cache outside the chat
pipeline (1.2.0, R12-08)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from chat_b2_support import QUESTION, TEXT, install_fake_redis, make_world, run_pipeline
from chat_golden_support import SeedDoc
from sqlalchemy.ext.asyncio import AsyncSession
from test_query_retrieval_service import (
    FakeEmbeddingProvider,
    FakeQdrantClient,
    FakeQdrantResult,
)

from app.application.chat.permission_fingerprint import compute_permission_fingerprint
from app.application.chat.pipeline.cache_keys import (
    _gate_material,
    answer_exact_key,
    answer_space_key,
    retrieval_key,
    settings_digest,
)
from app.application.chat.pipeline.cache_state import AnswerCacheHit
from app.application.chat.pipeline.stages._retrieval_cache import (
    RetrievalCacheSlot,
    lookup_retrieval,
    store_retrieval,
)
from app.application.chat.pipeline.stages.answer_cache import result_cache_record
from app.clients import redis_client as redis_module
from app.core import cache
from app.core.cache import OrgScope
from app.core.config import settings
from app.core.metrics import CHAT_RESULT_CACHE_TOTAL, record_chat_result_cache
from app.domains.chat.services.answer_cache import (
    cosine_similarity,
    find_semantic,
    read_answer,
)
from app.domains.chat.services.query_embedding_cache import CachedEmbedding
from app.domains.chat.services.query_retrieval_service import QueryRetrievalService
from app.domains.chat.services.query_rewrite_cache import (
    query_rewrite_key,
    rewrite_cached,
)
from app.domains.chat.services.query_rewriting_service import QueryRewritingResult
from app.workers.evaluation import question as eval_question

pytestmark = [pytest.mark.asyncio]


@pytest.fixture(autouse=True)
def _answer_cache_off(monkeypatch: pytest.MonkeyPatch) -> None:
    # The answer cache would end a repeated run before rewrite and retrieval.
    monkeypatch.setattr(settings, "chat_answer_cache_enabled", False)


class _Rewriter:
    def __init__(self, result: QueryRewritingResult) -> None:
        self.result = result
        self.calls = 0

    async def rewrite(self, question: str, **_kwargs: Any) -> QueryRewritingResult:
        self.calls += 1
        return self.result


def _rewrite(**overrides: Any) -> QueryRewritingResult:
    values: dict[str, Any] = {
        "original_query": "What is PTO?",
        "primary_query": "What is paid time off (PTO)?",
        "strategy": "rewrite",
        "rewriting_applied": True,
        "provider_key": "openai",
        "model_name": "gpt-test",
        "from_model": True,
    }
    return QueryRewritingResult(**{**values, **overrides})


async def _rewrite_once(service: _Rewriter, question: str, org: Any) -> QueryRewritingResult:
    return await rewrite_cached(
        service,
        organization_id=org,
        question=question,
        profile_rewriting_enabled=True,
        profile_decomposition_enabled=True,
        max_sub_queries=None,
        resolved_profile=None,
    )


@pytest.mark.isolation
async def test_rewrite_cache_hit_miss_isolation_and_fallbacks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    org, other_org = uuid4(), uuid4()
    service = _Rewriter(_rewrite())

    first = await _rewrite_once(service, "What is PTO?", org)
    second = await _rewrite_once(service, "  what is pto? ", org)
    third = await _rewrite_once(service, "What is PTO?", other_org)

    assert service.calls == 2
    assert first.cache_hit is False and third.cache_hit is False
    assert second.cache_hit is True and second.usage is None
    assert second.primary_query == "What is paid time off (PTO)?"
    assert second.original_query == "  what is pto? " and second.rewriting_applied is True

    original = _Rewriter(_rewrite(strategy="original", primary_query="Q", from_model=True))
    await _rewrite_once(original, "Leave policy?", org)
    hit = await _rewrite_once(original, "LEAVE POLICY?", org)
    assert hit.cache_hit is True and hit.primary_query == "LEAVE POLICY?"
    assert hit.rewriting_applied is False

    fallback = _Rewriter(_rewrite(from_model=False))
    await _rewrite_once(fallback, "Unparsed?", org)
    await _rewrite_once(fallback, "Unparsed?", org)
    assert fallback.calls == 2

    monkeypatch.setattr(settings, "chat_rewrite_cache_enabled", False)
    disabled = _Rewriter(_rewrite())
    await _rewrite_once(disabled, "What is PTO?", org)
    assert disabled.calls == 1


def test_rewrite_key_separates_model_switches_and_question() -> None:
    base: dict[str, Any] = {
        "provider_key": "openai",
        "model_name": "m",
        "rewriting_enabled": True,
        "decomposition_enabled": True,
        "max_sub_queries": 2,
        "question": "What is PTO?",
    }
    key = query_rewrite_key(**base)
    assert key == query_rewrite_key(**{**base, "question": " what is  pto? "})
    assert "pto" not in key.lower()
    for change in (
        {"model_name": "n"},
        {"provider_key": "anthropic"},
        {"decomposition_enabled": False},
        {"max_sub_queries": 3},
        {"question": "Other?"},
    ):
        assert key != query_rewrite_key(**{**base, **change})


async def test_pipeline_rewrite_cache_skips_the_second_rewrite_call(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "feature_enable_query_rewriting", True)
    monkeypatch.setattr(settings, "chat_retrieval_cache_enabled", False)
    world = await make_world(db_session, monkeypatch)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert world.calls("rewrite") == 1
    assert first.cache.rewrite_hit is False and second.cache.rewrite_hit is True
    assert not [entry for entry in second.ledger.entries if entry.stage == "rewrite"]
    record = second.persist.trust_metadata.result_cache  # type: ignore[union-attr]
    assert record is not None and record.rewrite_cache_hit is True
    assert record.answer_served_from_cache is False


async def test_retrieval_cache_reuses_the_access_filtered_chunks(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    redis = install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert len(world.embed.calls) == 1
    assert world.calls("answer") == 2
    assert second.cache.retrieval_hit is True and first.cache.retrieval_hit is False
    assert [c.chunk_id for c in second.retrieval.retrieved_chunks] == [
        c.chunk_id for c in first.retrieval.retrieved_chunks
    ]
    assert second.generation.answer == first.generation.answer
    assert not [entry for entry in second.ledger.entries if entry.stage == "retrieve"]
    record = second.persist.trust_metadata.result_cache  # type: ignore[union-attr]
    assert record is not None and record.retrieval_cache_hit is True
    keys = [key for key in redis.keyspace.strings if ":chat_retrieval:" in key]
    assert len(keys) == 1 and str(world.organization.id) in keys[0]


async def test_retrieval_cache_is_skipped_or_not_stored_when_it_does_not_apply(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    redis = install_fake_redis(monkeypatch)
    world = await make_world(
        db_session, monkeypatch, docs=[SeedDoc("b2-r1", TEXT, 0.92), SeedDoc("b2-r2", TEXT, 0.9)]
    )
    ctx = await run_pipeline(db_session, world.principal)

    ctx.cache.fingerprint_resolved = False
    monkeypatch.setattr(settings, "chat_answer_cache_max_scope_documents", 1)
    assert await lookup_retrieval(ctx, db_session, hybrid=False) is None
    assert ctx.cache.fingerprint is None

    ctx.retrieval.graph_enabled = True
    assert await lookup_retrieval(ctx, db_session, hybrid=False) is None

    before = set(redis.keyspace.strings)
    ctx.retrieval.parallel_result = None
    await store_retrieval(ctx, RetrievalCacheSlot(version=1, key="partial"))
    assert set(redis.keyspace.strings) == before


@pytest.mark.isolation
async def test_retrieval_cache_serves_a_user_with_the_same_access_only(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    await run_pipeline(db_session, world.principal)
    other = await make_world(db_session, monkeypatch, docs=[SeedDoc("b2-iso", TEXT, 0.92)])

    ctx = await run_pipeline(db_session, other.principal)

    assert ctx.cache.retrieval_hit is False
    assert all(
        str(chunk.document_id) != str(doc_id)
        for chunk in ctx.retrieval.retrieved_chunks
        for doc_id, _ in world.seeded.values()
    )


async def test_permission_fingerprint_reflects_scope_and_access(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    (document_id, _chunk) = next(iter(world.seeded.values()))
    common: dict[str, Any] = {
        "principal": world.principal,
        "organization_id": world.organization.id,
        "user_id": world.user.id,
        "max_documents": 10,
    }

    member = await compute_permission_fingerprint(
        db_session, user_roles=["member"], document_ids=None, **common
    )
    admin = await compute_permission_fingerprint(
        db_session, user_roles=["admin"], document_ids=None, **common
    )
    scoped = await compute_permission_fingerprint(
        db_session, user_roles=["member"], document_ids=[document_id], **common
    )
    empty = await compute_permission_fingerprint(
        db_session, user_roles=["member"], document_ids=[], **common
    )

    assert member is not None and admin is not None
    assert member != admin
    assert scoped == member
    assert empty is not None and empty != member


async def test_settings_digest_and_keys_cover_every_input(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    ctx = await run_pipeline(db_session, world.principal)
    digest = settings_digest(ctx)

    monkeypatch.setattr(settings, "chat_lean_prompt_enabled", not settings.chat_lean_prompt_enabled)
    assert settings_digest(ctx) != digest
    ctx.config.stage_gate = None
    ctx.config.rag_profile = None
    ctx.config.answer_prompt_version = None
    ctx.config.answer_prompt_template = None
    ctx.config.rerank_settings = None
    ctx.config.ai_effective_policy = None
    assert _gate_material(ctx) is None
    assert len(settings_digest(ctx)) == 64

    space = answer_space_key(fingerprint="f", generation="g", digest="d")
    assert space != answer_space_key(fingerprint="f2", generation="g", digest="d")
    assert answer_exact_key(space_key=space, question=QUESTION) == answer_exact_key(
        space_key=space, question=QUESTION.upper()
    )
    key = retrieval_key(fingerprint="f", generation="g", digest="d", queries=["a"], options={})
    assert key != retrieval_key(
        fingerprint="f", generation="g", digest="d", queries=["b"], options={}
    )


async def test_semantic_lookup_and_similarity(monkeypatch: pytest.MonkeyPatch) -> None:
    install_fake_redis(monkeypatch)
    scope = OrgScope(uuid4())

    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([1.0], [1.0, 2.0]) == 0.0
    assert cosine_similarity([], []) == 0.0
    assert cosine_similarity([0.0, 0.0], [0.0, 0.0]) == 0.0
    assert await find_semantic(scope, "space", [1.0, 0.0]) is None
    assert await read_answer(scope, "missing") == (cache.now_ms(), None)


async def test_semantic_index_keeps_the_newest_entries_and_threshold(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_semantic_answer_cache_enabled", True)
    monkeypatch.setattr(settings, "chat_semantic_answer_cache_max_entries", 1)
    monkeypatch.setattr(settings, "chat_answer_cache_enabled", True)
    world = await make_world(db_session, monkeypatch)

    first = await run_pipeline(db_session, world.principal)
    lookup = first.cache.answer_lookup
    assert lookup is not None
    # An orthogonal vector never matches; the stored question's own vector does.
    assert await find_semantic(OrgScope(world.organization.id), lookup.space_key, [0.0]) is None
    vector = lookup.question_vector
    assert vector is not None
    hit = await find_semantic(OrgScope(world.organization.id), lookup.space_key, vector)
    assert hit is not None and hit.answer == first.generation.answer


def test_result_cache_record_is_absent_without_a_hit() -> None:
    class _Ctx:
        def __init__(self) -> None:
            from app.application.chat.pipeline.cache_state import CacheState

            self.cache = CacheState()

    ctx: Any = _Ctx()
    assert result_cache_record(ctx) is None
    generated = datetime(2026, 1, 1, tzinfo=UTC)
    ctx.cache.answer_hit = AnswerCacheHit(kind="exact", original_generated_at=generated)
    record = result_cache_record(ctx)
    assert record is not None and record.original_generated_at == generated


async def test_cache_available_needs_the_switch_and_both_clients(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    assert cache.cache_available() is True
    monkeypatch.setattr(settings, "cache_enabled", False)
    assert cache.cache_available() is False
    monkeypatch.setattr(settings, "cache_enabled", True)
    monkeypatch.setattr(redis_module, "redis_client", None)
    assert cache.cache_available() is False


def _qdrant(org: Any) -> FakeQdrantClient:
    return FakeQdrantClient(
        results=[
            FakeQdrantResult(
                score=0.8,
                payload={
                    "organization_id": str(org),
                    "document_id": str(uuid4()),
                    "chunk_id": str(uuid4()),
                    "filename": "a.pdf",
                    "page_number": 1,
                    "text": "Text.",
                },
            )
        ]
    )


async def test_agent_retrieval_shares_the_query_embedding_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    org, other_org = uuid4(), uuid4()
    provider = FakeEmbeddingProvider()
    service = QueryRetrievalService(embedding_provider=provider, qdrant_client=_qdrant(org))

    first = await service.embed_and_retrieve(
        question="Leave?", organization_id=org, document_ids=None, initial_top_k=3
    )
    second = await service.embed_and_retrieve(
        question=" leave? ", organization_id=org, document_ids=None, initial_top_k=3
    )
    await service.embed_and_retrieve(
        question="Leave?", organization_id=other_org, document_ids=None, initial_top_k=3
    )
    explicit = FakeEmbeddingProvider()
    await service.embed_and_retrieve(
        question="Leave?",
        organization_id=org,
        document_ids=None,
        initial_top_k=3,
        provider=explicit,
    )

    assert len(provider.calls) == 2
    assert first.embedding_prompt_tokens == 11 and second.embedding_prompt_tokens == 0
    assert len(explicit.calls) == 1


async def test_evaluation_worker_embeds_through_the_cache(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    install_fake_redis(monkeypatch)
    calls: list[str] = []

    async def fake_cached(service: Any, *, organization_id: Any, question: str) -> Any:
        calls.append(question)
        return CachedEmbedding(vector=[0.1], prompt_tokens=0, cache_hit=True)

    monkeypatch.setattr(eval_question, "embed_query_cached", fake_cached)
    # ``config`` is a placeholder: the run stops right after the embedding.
    with pytest.raises(AttributeError):
        await eval_question._evaluate_question_pipeline_async(
            question_text="Leave?",
            expected_answer=None,
            expected_document_id=None,
            expected_page_number=None,
            organization_id=uuid4(),
            config=Any,  # type: ignore[arg-type]
            llm_service=Any,  # type: ignore[arg-type]
            retrieval_service=QueryRetrievalService(embedding_provider=FakeEmbeddingProvider()),
        )
    assert calls == ["Leave?"]


def test_result_cache_metric_counts_and_never_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    def count() -> float:
        return float(CHAT_RESULT_CACHE_TOTAL.labels(cache="answer", result="hit")._value.get())

    monkeypatch.setattr(settings, "metrics_enabled", False)
    before = count()
    record_chat_result_cache("answer", "hit")
    assert count() == before
    monkeypatch.setattr(settings, "metrics_enabled", True)
    record_chat_result_cache("answer", "hit")
    assert count() == before + 1

    class Broken:
        def labels(self, **_: Any) -> Any:
            raise RuntimeError("x")

    monkeypatch.setattr("app.core.metrics.CHAT_RESULT_CACHE_TOTAL", Broken())
    record_chat_result_cache("answer", "hit")
