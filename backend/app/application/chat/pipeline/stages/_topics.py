"""Restricted topics in the chat (1.9.0, R19-05): question, selected context, and answer.

Nothing runs, and nothing is read, unless the organization has ``ai_security_inline_guard``
on (from the flag overrides the stage gate loaded) and a topic detector that blocks answers.
A blocked turn is refused like an AI response policy block, and so is one that could not be
checked (``answer_topics``). Logs and stored rules carry the
detector id, never text.
"""

from __future__ import annotations

from fastapi import status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.answer_topics import (
    UNCHECKED_ANSWER,
    AnswerTopicGuard,
    load_answer_topics,
)
from app.application.chat.pipeline.context import NOT_FOUND_ANSWER, ChatContext, no_conflict
from app.application.chat.pipeline.stage_gates import gate_for
from app.application.chat.pipeline.stages._confidence import score_not_found
from app.core.logging import log_query_event
from app.domains.ai_response_policy.services.policy_engine import PolicyEvaluationResult


async def load_topics(ctx: ChatContext, db_session: AsyncSession) -> None:
    if not gate_for(ctx).flag("ai_security_inline_guard"):
        return
    request, cfg = ctx.request, ctx.config
    cfg.answer_topics = await load_answer_topics(db_session, request.organization_id)
    if cfg.answer_topics:
        cfg.topic_guard = AnswerTopicGuard(
            request.organization_id, cfg.answer_topics, user_id=request.user_id
        )


async def _blocked(ctx: ChatContext, texts: list[str], stage: str) -> PolicyEvaluationResult | None:
    cfg = ctx.config
    if cfg.topic_guard is None or not texts:
        return None
    # The check calls models: no database connection may wait for it.
    await ctx.sessions.end_read()
    refusal = await cfg.topic_guard.check(texts, stage=stage)
    if refusal is None:
        return None
    policy = cfg.ai_effective_policy
    message = (policy.refusal_message if policy is not None else None) or NOT_FOUND_ANSWER
    result = PolicyEvaluationResult(
        blocked=True,
        violated_rules=list(refusal.rules),
        refusal_message=message if refusal.matched else UNCHECKED_ANSWER,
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


def _withhold(ctx: ChatContext, result: PolicyEvaluationResult) -> None:
    """Refuse the turn and drop everything that repeats the withheld text: the claims of the
    verifier, the refined draft, and the summary of a source conflict."""
    gen, ver, ret = ctx.generation, ctx.verification, ctx.retrieval
    ver.ai_policy_result = result
    ver.grounded_verifier_result = None
    ver.critic_result = None
    ver.refiner_result = None
    ret.conflict_detection_result = no_conflict()
    ver.confidence_signals = []
    gen.not_found = True
    gen.answer = result.refusal_message or NOT_FOUND_ANSWER
    gen.citations = []
    score_not_found(ctx)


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
    ret.selected_chunks = []
    ret.parent_context_map = {}
    _withhold(ctx, result)
    return True


async def topic_blocks_answer(ctx: ChatContext) -> None:
    gen = ctx.generation
    if gen.not_found or not gen.answer.strip():
        return
    result = await _blocked(ctx, [gen.answer], "answer")
    if result is not None:
        _withhold(ctx, result)
