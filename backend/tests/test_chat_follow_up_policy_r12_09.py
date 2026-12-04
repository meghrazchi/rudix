"""AI response policy and answer cache on condensed follow-up questions (1.2.0, R12-09).

Stage 2 checks the question as asked against the organisation's topic policy. With
``CHAT_HISTORY_MODE=condense`` a follow-up can bring a blocked topic back from the history,
so the standalone question is checked again: a block refuses the turn exactly like a
pre-generation block, and logs and usage metadata carry codes only, never question text.
"""

from __future__ import annotations

import json
from typing import Any

import pytest
import structlog
from chat_b2_support import install_fake_redis, make_world, run_pipeline
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_chat_follow_up_r12_09 import (
    FOLLOW_UP,
    STANDALONE,
    _HistoryProvider,
    _requests,
    _usage_metadata,
)

from app.application.chat.pipeline.stages import condense as condense_stage
from app.core.config import settings
from app.domains.ai_response_policy.repositories.ai_response_policy import (
    AiResponsePolicyRepository,
)
from app.models.ai_response_policy import PolicyEvaluationLog

REFUSAL = "This topic is not available in chat."
# Only in the standalone question: neither the first question nor the follow-up carry it.
BLOCKED_TOPIC = "leave carry over"


@pytest.fixture
def condense_mode(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "chat_history_mode", "condense")


async def _activate_policy(db: AsyncSession, organization_id: Any, topic: str) -> None:
    repo = AiResponsePolicyRepository()
    policy = await repo.create(
        db,
        organization_id=organization_id,
        policy_name="Topic block",
        blocked_topics=[topic],
        refusal_message=REFUSAL,
    )
    await repo.activate(db, organization_id=organization_id, policy=policy)
    await db.commit()


async def test_blocked_topic_in_the_condensed_question_is_refused(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, condense_mode: None
) -> None:
    provider = _HistoryProvider()
    world = await make_world(db_session, monkeypatch, provider=provider)
    await _activate_policy(db_session, world.organization.id, BLOCKED_TOPIC)
    first = await run_pipeline(db_session, world.principal)
    assert first.generation.answer != REFUSAL
    answers = len(_requests(provider, "answer"))
    counted: list[str] = []
    monkeypatch.setattr(condense_stage, "record_chat_history_condense", counted.append)

    with structlog.testing.capture_logs() as logs:
        ctx = await run_pipeline(
            db_session,
            world.principal,
            question=FOLLOW_UP,
            chat_session_id=str(first.ids.chat_session_id),
        )

    # Refused like a pre-generation block: no retrieval, no answer call, the policy refusal.
    assert (ctx.history.method, ctx.history.reason) == ("blocked", "policy")
    assert counted == ["blocked"]
    assert ctx.config.blocked and ctx.generation.not_found
    assert ctx.generation.answer == REFUSAL
    assert ctx.generation.citations == []
    assert ctx.verification.ai_policy_result.blocked
    assert ctx.verification.ai_policy_result.violated_rules == [f"blocked_topic:{BLOCKED_TOPIC}"]
    assert ctx.retrieval.retrieved_chunks == []
    assert len(_requests(provider, "answer")) == answers
    assert ctx.cache.answer_lookup is None
    assert ctx.persist.assistant_message is not None

    rejected = [e for e in logs if e["event"] == "query.rejected.policy_topic_blocked"]
    assert len(rejected) == 1 and rejected[0]["source"] == "condensed_question"
    condensed = [e for e in logs if e["event"] == "query.history.condensed"]
    assert condensed[0]["method"] == "blocked" and condensed[0]["reason"] == "policy"
    # No question text in the logs or the usage metadata.
    dumped = json.dumps(logs, default=str)
    assert STANDALONE not in dumped and FOLLOW_UP not in dumped
    metadata = await _usage_metadata(db_session, world.organization.id)
    assert metadata[-1]["conversation_history"] == {
        "method": "blocked",
        "reason": "policy",
        "rewritten": True,
        "prior_turn_count": 1,
        "turns_used": 1,
        "summary_used": False,
    }
    assert STANDALONE not in json.dumps(metadata) and FOLLOW_UP not in json.dumps(metadata)

    # The AI policy log records the block like a pre-generation block.
    outcomes = (
        (
            await db_session.execute(
                select(PolicyEvaluationLog.outcome)
                .where(PolicyEvaluationLog.organization_id == world.organization.id)
                .order_by(PolicyEvaluationLog.created_at)
            )
        )
        .scalars()
        .all()
    )
    assert outcomes[-1] == ctx.verification.ai_policy_result.outcome
    assert outcomes[-1] != outcomes[0]


async def test_allowed_condensed_question_is_answered(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, condense_mode: None
) -> None:
    provider = _HistoryProvider()
    world = await make_world(db_session, monkeypatch, provider=provider)
    await _activate_policy(db_session, world.organization.id, "salary")
    first = await run_pipeline(db_session, world.principal)
    ctx = await run_pipeline(
        db_session,
        world.principal,
        question=FOLLOW_UP,
        chat_session_id=str(first.ids.chat_session_id),
    )
    assert (ctx.history.method, ctx.history.reason) == ("model", "reference")
    assert ctx.question == STANDALONE
    assert not ctx.config.blocked
    assert not ctx.verification.ai_policy_result.blocked
    assert STANDALONE in _requests(provider, "answer")[-1].prompt
    assert ctx.generation.answer != REFUSAL


async def test_answer_cache_key_carries_the_condensed_question(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, condense_mode: None
) -> None:
    """The same follow-up in two conversations about different things never shares a cached
    answer: the key carries the standalone question (``ctx.question``), not the follow-up."""
    install_fake_redis(monkeypatch)
    monkeypatch.setattr(settings, "chat_semantic_answer_cache_enabled", False)
    provider = _HistoryProvider()
    world = await make_world(db_session, monkeypatch, provider=provider)

    async def follow_up(condensed: str) -> Any:
        provider.condensed = condensed
        first = await run_pipeline(db_session, world.principal)
        return await run_pipeline(
            db_session,
            world.principal,
            question=FOLLOW_UP,
            chat_session_id=str(first.ids.chat_session_id),
        )

    stored = await follow_up(STANDALONE)
    assert stored.cache.answer_hit is None
    other = await follow_up("How many days of sick leave carry over to next year?")
    assert other.question != STANDALONE
    assert other.cache.answer_hit is None
    same = await follow_up(STANDALONE)
    assert same.cache.answer_hit is not None
    assert same.generation.answer == stored.generation.answer
