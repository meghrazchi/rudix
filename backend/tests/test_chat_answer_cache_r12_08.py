"""Exact and semantic answer cache of the chat pipeline (1.2.0, R12-08)."""

from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
from chat_b2_support import (
    QUESTION,
    TEXT,
    B2World,
    install_fake_redis,
    make_world,
    principal_for,
    run_pipeline,
)
from chat_golden_providers import RecordingChatProvider
from chat_golden_support import SeedDoc
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.stages.answer_cache import (
    _cacheable,
    store_answer_in_cache,
)
from app.clients import redis_client as redis_module
from app.core.cache_invalidation import apply_invalidations
from app.core.config import settings
from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.models.authorization import ResourceAccessDeny
from app.models.document import Document
from app.models.enums import OrganizationRole
from app.models.organization_member import OrganizationMember
from app.models.usage import UsageEvent
from app.models.user import User
from tests.redis_fakes import BrokenRedis

pytestmark = [pytest.mark.asyncio]


def _answers(world: B2World) -> int:
    return world.calls("answer")


async def _usage(db_session: AsyncSession, world: B2World) -> list[UsageEvent]:
    rows = await db_session.execute(
        select(UsageEvent)
        .where(
            UsageEvent.organization_id == world.organization.id,
            UsageEvent.event_type == "chat.completion",
        )
        .order_by(UsageEvent.created_at)
    )
    return list(rows.scalars().all())


async def _second_member(db_session: AsyncSession, world: B2World) -> User:
    user = User(
        organization_id=world.organization.id,
        external_auth_id=f"b2-second-{uuid4().hex[:8]}",
        email=f"b2-second-{uuid4().hex[:8]}@example.com",
    )
    db_session.add(user)
    await db_session.flush()
    db_session.add(
        OrganizationMember(
            organization_id=world.organization.id,
            user_id=user.id,
            role=OrganizationRole.member.value,
        )
    )
    await db_session.commit()
    return user


async def test_repeated_question_is_served_from_the_cache(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal, question=f"  {QUESTION.upper()} ")

    assert _answers(world) == 1
    assert len(world.embed.calls) == 1
    assert first.generation.not_found is False
    assert second.generation.answer == first.generation.answer
    assert [c.chunk_id for c in second.generation.citations] == [
        c.chunk_id for c in first.generation.citations
    ]
    assert second.verification.confidence_score == first.verification.confidence_score
    assert second.ledger.totals().total_tokens == 0
    assert first.cache.answer_hit is None
    hit = second.cache.answer_hit
    assert hit is not None and hit.kind == "exact"
    assert first.persist.assistant_message is not None
    assert hit.original_generated_at == first.persist.assistant_message.created_at
    record = second.persist.trust_metadata.result_cache  # type: ignore[union-attr]
    assert record is not None and record.answer_served_from_cache is True
    assert record.answer_cache_kind == "exact"
    assert first.persist.trust_metadata.result_cache is None  # type: ignore[union-attr]
    usage = await _usage(db_session, world)
    assert len(usage) == 2
    assert "cache_hit" not in usage[0].metadata_json
    assert usage[1].metadata_json["cache_hit"] is True
    assert usage[1].metadata_json["answer_cache_kind"] == "exact"
    assert usage[1].input_tokens == 0 and usage[1].output_tokens == 0
    steps = [
        event.payload["step_key"]
        for event in second.emitter.events  # type: ignore[attr-defined]
        if event.type == "activity.step.update" and event.payload
    ]
    assert "answer_cache" in steps


@pytest.mark.isolation
async def test_another_organization_never_gets_the_cached_answer(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    await run_pipeline(db_session, world.principal)
    other = await make_world(db_session, monkeypatch, docs=[SeedDoc("b2-other", TEXT, 0.92)])

    ctx = await run_pipeline(db_session, other.principal)

    assert ctx.cache.answer_hit is None
    assert other.calls("answer") == 1


@pytest.mark.isolation
async def test_same_access_is_shared_and_different_access_misses(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    # Members are added first: a membership change bumps the organization cache version.
    peer = await _second_member(db_session, world)
    restricted = await _second_member(db_session, world)
    (document_id, _chunk_id) = next(iter(world.seeded.values()))
    db_session.add(
        ResourceAccessDeny(
            organization_id=world.organization.id,
            user_id=restricted.id,
            principal_type="user",
            principal_value=str(restricted.id),
            resource_type="document",
            resource_id=str(document_id),
            action="cite",
            status="active",
        )
    )
    await db_session.commit()
    await run_pipeline(db_session, world.principal)

    shared = await run_pipeline(
        db_session, principal_for(peer, world.organization, OrganizationRole.member)
    )

    denied = await run_pipeline(
        db_session, principal_for(restricted, world.organization, OrganizationRole.member)
    )

    assert shared.cache.answer_hit is not None
    assert denied.cache.answer_hit is None
    assert all(str(c.document_id) != str(document_id) for c in denied.generation.citations)


async def test_document_change_invalidates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    await run_pipeline(db_session, world.principal)
    (document_id, _chunk_id) = next(iter(world.seeded.values()))
    document = await db_session.get(Document, document_id)
    assert document is not None
    document.trust_status = "stale"
    await db_session.commit()

    ctx = await run_pipeline(db_session, world.principal)

    assert ctx.cache.answer_hit is None
    assert _answers(world) == 2


async def test_permission_change_invalidates(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    await run_pipeline(db_session, world.principal)
    # A role, membership, or policy change bumps the organization cache version.
    await apply_invalidations({"org": {str(world.organization.id)}, "user": set()})

    ctx = await run_pipeline(db_session, world.principal)

    assert ctx.cache.answer_hit is None
    assert _answers(world) == 2


async def test_not_found_answers_are_never_cached(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    provider = RecordingChatProvider(
        responders={
            "answer": lambda _prompt: json.dumps({"answer": "", "not_found": True, "citations": []})
        }
    )
    world = await make_world(db_session, monkeypatch, provider=provider)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert first.generation.not_found is True
    assert second.cache.answer_hit is None


async def test_ai_policy_post_check_runs_on_a_hit(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    repo = AiResponsePolicyRepository()
    policy = await repo.create(
        db_session,
        organization_id=world.organization.id,
        policy_name="Disclaimer",
        # A warning (not a block) attaches the disclaimer in the post-check.
        min_confidence_threshold=0.99,
        no_answer_behavior="warn",
        disclaimer_text="Generated from your documents.",
        disclaimer_position="append",
    )
    await repo.activate(db_session, organization_id=world.organization.id, policy=policy)
    await db_session.commit()

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert second.cache.answer_hit is not None
    assert second.generation.answer == first.generation.answer
    assert second.generation.answer.count("Generated from your documents.") == 1
    assert second.verification.ai_policy_result.warned is True


async def test_redis_failure_falls_back_to_generation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await make_world(db_session, monkeypatch)
    monkeypatch.setattr(redis_module, "redis_client", BrokenRedis())
    monkeypatch.setattr(settings, "cache_enabled", True)

    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)

    assert first.cache.answer_hit is None and second.cache.answer_hit is None
    assert _answers(world) == 2


async def test_disabled_and_too_large_scopes_skip_the_cache(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(
        db_session, monkeypatch, docs=[SeedDoc("b2-x", TEXT, 0.92), SeedDoc("b2-y", TEXT, 0.9)]
    )
    monkeypatch.setattr(settings, "chat_answer_cache_max_scope_documents", 1)
    first = await run_pipeline(db_session, world.principal)
    assert first.cache.fingerprint_resolved and first.cache.fingerprint is None
    assert first.cache.answer_lookup is None

    monkeypatch.setattr(settings, "chat_answer_cache_max_scope_documents", 2000)
    monkeypatch.setattr(settings, "chat_answer_cache_enabled", False)
    await run_pipeline(db_session, world.principal)
    third = await run_pipeline(db_session, world.principal)
    assert third.cache.answer_lookup is None and third.cache.answer_hit is None


async def test_semantic_cache_serves_a_similar_question(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_semantic_answer_cache_enabled", True)
    world = await make_world(db_session, monkeypatch)

    first = await run_pipeline(db_session, world.principal)
    # The fake embedding is the same vector for every text: similarity 1.0.
    second = await run_pipeline(
        db_session, world.principal, question="How much annual leave does an employee get?"
    )

    assert first.cache.answer_lookup is not None
    assert first.cache.answer_lookup.question_vector is not None
    assert second.cache.answer_hit is not None and second.cache.answer_hit.kind == "semantic"
    assert _answers(world) == 1
    assert second.persist.trust_metadata.result_cache.answer_cache_kind == "semantic"  # type: ignore[union-attr]


async def test_semantic_embedding_failure_is_a_miss(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_semantic_answer_cache_enabled", True)
    world = await make_world(db_session, monkeypatch)

    async def broken(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("embedding down")

    monkeypatch.setattr(
        "app.application.chat.pipeline.stages.answer_cache.embed_query_cached", broken
    )
    ctx = await run_pipeline(db_session, world.principal)

    assert ctx.cache.answer_hit is None
    assert ctx.cache.answer_lookup is not None
    assert ctx.cache.answer_lookup.question_vector is None


async def test_uncacheable_runs_are_not_stored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    redis = install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    ctx = await run_pipeline(db_session, world.principal)
    assert _cacheable(ctx) is True

    ctx.verification.confidence_category = "low"
    assert _cacheable(ctx) is False
    ctx.verification.confidence_category = "high"
    ctx.verification.verification_failed = True
    assert _cacheable(ctx) is False
    ctx.verification.verification_failed = False
    ctx.degradations.append({"stage": "verify", "reason": "timeout"})
    assert _cacheable(ctx) is False

    lookup = ctx.cache.answer_lookup
    assert lookup is not None
    lookup.exact_key = "uncacheable"
    await store_answer_in_cache(ctx)
    assert not [key for key in redis.keyspace.strings if key.endswith(":uncacheable")]

    ctx.cache.answer_lookup = None
    await store_answer_in_cache(ctx)


async def test_sentence_sources_come_back_with_the_cached_answer(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    install_fake_redis(monkeypatch)
    world = await make_world(db_session, monkeypatch)
    first = await run_pipeline(db_session, world.principal)
    second = await run_pipeline(db_session, world.principal)
    assert second.cache.answer_hit is not None
    ranges = second.generation.source_ranges
    assert ranges and ranges == first.generation.source_ranges
    assert {chunk for item in ranges for chunk in item.chunk_ids} <= {
        str(citation.chunk_id) for citation in second.generation.citations
    }
