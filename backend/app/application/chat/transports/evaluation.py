"""Evaluation adapter of the chat pipeline (1.2.0, R12-11).

The evaluation worker answers each question of an evaluation set through the same
``ChatPipeline`` a user's question goes through, so query rewriting, retrieval, rerank,
context packing, generation and repair, the verifier, and the caches are measured as users
experience them. Differences from a chat transport:

- transport label ``evaluation``; events are collected and dropped;
- no quota: the question quota is neither checked nor incremented (the evaluation run
  itself is counted against the ``evaluations`` quota when it is started);
- no persistence to user sessions: the last stage is ``EvaluationPersistStage``, which
  writes one usage event tagged ``evaluation`` and nothing else;
- the result caches are bypassed by default (``cache_mode="cold"``); ``"warm"`` leaves them
  on, to measure hit rates; a run with setting overrides reads the caches but never stores
  an answer (``store_answer=False``);
- a cancelled question books its partial usage as ``evaluation.chat_completion`` for the
  run's usage user and run id, never as chat usage.

Authorisation is not relaxed: the principal's document access, source scope, AI policy,
plan stage limits, and organisation scoping apply exactly as on ``POST /chat``. Refusals
raise ``ChatPipelineError`` with the same safe codes.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any, Literal
from uuid import UUID

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.deps import ChatPipelineDeps, SessionFactory, default_deps
from app.application.chat.pipeline.events import CollectingEmitter
from app.application.chat.pipeline.partial_usage import CancelledUsageTarget
from app.application.chat.pipeline.pipeline import ChatPipeline, default_stages
from app.application.chat.pipeline.request_helpers import _principal_user_and_org
from app.application.chat.pipeline.runner import Stage
from app.application.chat.pipeline.sessions import ShortSessionScope
from app.application.chat.pipeline.stages.evaluation_persist import (
    EVALUATION_USAGE_EVENT,
    EVALUATION_USAGE_TAG,
    EvaluationPersistStage,
)
from app.application.chat.pipeline.stages.persist import PersistStage
from app.auth.models import AuthenticatedPrincipal
from app.core.result_cache_bypass import bypass_result_caches
from app.domains.chat.schemas.chat import ChatQueryRequest

EVALUATION_TRANSPORT = "evaluation"
CacheMode = Literal["cold", "warm"]


async def _no_quota(*_args: Any, **_kwargs: Any) -> None:
    """Evaluation questions do not consume or check the question quota."""
    return None


def evaluation_stages(
    *, evaluation_run_id: UUID, usage_user_id: UUID | None, store_answer: bool = True
) -> Sequence[Stage]:
    """``default_stages()`` with the persistence stage replaced."""
    persist = EvaluationPersistStage(
        evaluation_run_id=evaluation_run_id,
        usage_user_id=usage_user_id,
        store_answer=store_answer,
    )
    return [persist if isinstance(stage, PersistStage) else stage for stage in default_stages()]


def evaluation_cancelled_usage(
    *, evaluation_run_id: UUID, usage_user_id: UUID | None
) -> CancelledUsageTarget:
    """Book a cancelled question's spend on the evaluation run, not as chat usage."""
    return CancelledUsageTarget(
        event_type=EVALUATION_USAGE_EVENT,
        task_type="evaluation",
        user_id=usage_user_id,
        extra_metadata={
            "usage_tag": EVALUATION_USAGE_TAG,
            "evaluation_run_id": str(evaluation_run_id),
        },
    )


async def run_evaluation_query(
    *,
    principal: AuthenticatedPrincipal,
    payload: ChatQueryRequest,
    evaluation_run_id: UUID,
    usage_user_id: UUID | None,
    request_id: str | None,
    cache_mode: CacheMode = "cold",
    store_answer: bool = True,
    session_factory: SessionFactory | None = None,
    deps: ChatPipelineDeps = default_deps,
) -> ChatContext:
    """Answer one evaluation question and return the finished run context."""
    _, organization_id = _principal_user_and_org(principal)
    pipeline = ChatPipeline(
        replace(deps, ensure_quota=_no_quota),
        stages=evaluation_stages(
            evaluation_run_id=evaluation_run_id,
            usage_user_id=usage_user_id,
            store_answer=store_answer,
        ),
        cancelled_usage=evaluation_cancelled_usage(
            evaluation_run_id=evaluation_run_id, usage_user_id=usage_user_id
        ),
    )
    scope = ShortSessionScope(
        organization_id=organization_id,
        session_factory=session_factory or deps.session_factory,
    )
    with bypass_result_caches(cache_mode == "cold"):
        return await pipeline.run(
            payload, principal, EVALUATION_TRANSPORT, CollectingEmitter(), scope, request_id
        )
