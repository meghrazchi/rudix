"""Restricted topics in the chat (1.9.0, R19-05): question, selected context, and answer.

Nothing runs, and nothing is read, unless the organization has ``ai_security_inline_guard``
on (from the flag overrides the stage gate loaded) and a topic detector that blocks answers.
A blocked turn is refused like an AI response policy block. Logs and stored rules carry the
detector id, never text.
"""

from __future__ import annotations

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.answer_topics import blocked_topics, load_answer_topics
from app.application.chat.pipeline.context import NOT_FOUND_ANSWER, ChatContext
from app.application.chat.pipeline.stage_gates import gate_for
from app.application.chat.pipeline.stages._confidence import score_not_found
from app.core.logging import log_query_event
from app.domains.ai_response_policy.services.policy_engine import PolicyEvaluationResult


async def load_topics(ctx: ChatContext, db_session: AsyncSession) -> None:
    if gate_for(ctx).flag("ai_security_inline_guard"):
        ctx.config.answer_topics = await load_answer_topics(db_session, ctx.request.organization_id)


async def _blocked(ctx: ChatContext, texts: list[str], stage: str) -> PolicyEvaluationResult | None:
    cfg = ctx.config
    if not cfg.answer_topics or not texts:
        return None
    topics = await blocked_topics(
        ctx.request.organization_id,
        cfg.answer_topics,
        texts,
        stage=stage,
        user_id=ctx.request.user_id,
    )
    if not topics:
        return None
    policy = cfg.ai_effective_policy
    result = PolicyEvaluationResult(
        blocked=True,
        violated_rules=[f"restricted_topic:{topic.id}" for topic in topics],
        refusal_message=(policy.refusal_message if policy is not None else None)
        or NOT_FOUND_ANSWER,
        policy_id=policy.policy_id if policy is not None else None,
        policy_source=policy.source if policy is not None else "none",
    )
    log_query_event(
        event="query.rejected.restricted_topic",
        organization_id=ctx.request.principal.organization_id,
        user_id=ctx.request.principal.user_id,
        job_id=ctx.job_id,
        status_code=status.HTTP_200_OK,
        violated_rules=result.violated_rules,
        source=stage,
    )
    return result


async def topic_blocks_question(ctx: ChatContext, question: str) -> bool:
    """Refuse the turn before retrieval, as the policy's own topic check does."""
    if ctx.config.blocked:
        return False
    result = await _blocked(ctx, [question], "question")
    if result is None:
        return False
    ctx.config.ai_pre_result = result
    ctx.generation.not_found = True
    return True


async def topic_blocks_context(ctx: ChatContext) -> bool:
    """Refuse the turn before the model sees passages about a restricted topic."""
    ret = ctx.retrieval
    if ctx.generation.not_found:
        return False
    texts = [chunk.text for chunk in ret.selected_chunks]
    texts += [str(text) for text in ret.parent_context_map.values()]
    result = await _blocked(ctx, texts, "context")
    if result is None:
        return False
    ctx.config.ai_pre_result = result
    ctx.verification.ai_policy_result = result
    ctx.generation.not_found = True
    ctx.generation.answer = result.refusal_message or NOT_FOUND_ANSWER
    ret.selected_chunks = []
    ret.parent_context_map = {}
    ctx.verification.confidence_signals = []
    score_not_found(ctx)
    return True


async def topic_blocks_answer(ctx: ChatContext) -> None:
    gen = ctx.generation
    if gen.not_found or not gen.answer.strip():
        return
    result = await _blocked(ctx, [gen.answer], "answer")
    if result is not None:
        ctx.verification.ai_policy_result = result
        gen.answer = result.refusal_message or NOT_FOUND_ANSWER
        gen.not_found = True
        gen.citations = []
