"""Automation adapter of the chat pipeline (AU-04).

An automation asks the same pipeline a person asks, with the same policies, injection guard,
verification, and document access of its owner. Differences from a chat transport:

- transport label ``automation``; events are dropped; no session and no messages;
- the question quota is not used (``automation_runs`` counts runs); tokens are counted;
- the result caches are bypassed: a result lists every document the model was given, and a
  cached answer does not carry them;
- ``passages`` limits the answer to given text: no rewriting, no search, no reranking;
- ``search_only`` stops after retrieval and never generates.

The principal comes from the database (``services/owner.py``), never from a token.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

from app.application.chat.pipeline.context import ChatContext
from app.application.chat.pipeline.deps import ChatPipelineDeps, SessionFactory, default_deps
from app.application.chat.pipeline.events import CollectingEmitter
from app.application.chat.pipeline.partial_usage import CancelledUsageTarget
from app.application.chat.pipeline.pipeline import ChatPipeline, default_stages
from app.application.chat.pipeline.request_helpers import _principal_user_and_org
from app.application.chat.pipeline.runner import Stage
from app.application.chat.pipeline.sessions import ShortSessionScope
from app.application.chat.pipeline.stages.automation_stages import (
    AUTOMATION_USAGE_EVENT,
    AUTOMATION_USAGE_TAG,
    AutomationPersistStage,
    CaptureContextStage,
    GivenPassagesStage,
    RefuseBlockedStage,
)
from app.application.chat.pipeline.stages.direct_answers import DirectAnswersStage
from app.application.chat.pipeline.stages.generate import GenerateStage
from app.application.chat.pipeline.stages.persist import PersistStage
from app.application.chat.pipeline.stages.rerank_pack import RerankPackStage
from app.application.chat.pipeline.stages.retrieve import RetrieveStage
from app.application.chat.pipeline.stages.rewrite import RewriteStage
from app.application.chat.pipeline.stages.verify import VerifyStage
from app.auth.models import AuthenticatedPrincipal
from app.core.result_cache_bypass import bypass_result_caches
from app.domains.chat.schemas.chat import ChatQueryRequest
from app.domains.chat.services.retrieved_chunk import RetrievedChunk

AUTOMATION_TRANSPORT = "automation"


async def _no_question_quota(*_args: Any, **_kwargs: Any) -> None:
    """A digest must not stop its owner from asking a question today."""


def automation_stages(
    *,
    automation_id: UUID,
    automation_run_id: UUID,
    captured: list[ChatContext],
    passages: Sequence[RetrievedChunk] | None = None,
    search_only: bool = False,
) -> Sequence[Stage]:
    stages: list[Stage] = [CaptureContextStage(captured)]
    for stage in default_stages():
        if isinstance(stage, PersistStage):
            stages.append(
                AutomationPersistStage(
                    automation_id=automation_id, automation_run_id=automation_run_id
                )
            )
        elif isinstance(stage, RetrieveStage) and passages is not None:
            stages.append(GivenPassagesStage(passages))
        elif isinstance(stage, RewriteStage) and (passages is not None or search_only):
            continue
        elif isinstance(stage, DirectAnswersStage) and (passages is not None or search_only):
            stages.append(RefuseBlockedStage())
        elif search_only and isinstance(stage, RerankPackStage | GenerateStage | VerifyStage):
            continue
        else:
            stages.append(stage)
    return stages


async def run_automation_query(
    *,
    principal: AuthenticatedPrincipal,
    payload: ChatQueryRequest,
    automation_id: UUID,
    automation_run_id: UUID,
    captured: list[ChatContext],
    passages: Sequence[RetrievedChunk] | None = None,
    search_only: bool = False,
    session_factory: SessionFactory | None = None,
    deps: ChatPipelineDeps = default_deps,
) -> ChatContext:
    """Answer (or only search) for one automation run and return the finished context.

    ``captured`` receives the context at the start, so its ledger can be read after an
    exception as well."""
    user_id, organization_id = _principal_user_and_org(principal)
    pipeline = ChatPipeline(
        replace(deps, ensure_quota=_no_question_quota),
        stages=automation_stages(
            automation_id=automation_id,
            automation_run_id=automation_run_id,
            captured=captured,
            passages=passages,
            search_only=search_only,
        ),
        cancelled_usage=CancelledUsageTarget(
            event_type=AUTOMATION_USAGE_EVENT,
            task_type="automation",
            user_id=user_id,
            extra_metadata={
                "usage_tag": AUTOMATION_USAGE_TAG,
                "automation_id": str(automation_id),
                "automation_run_id": str(automation_run_id),
            },
        ),
    )
    scope = ShortSessionScope(
        organization_id=organization_id,
        session_factory=session_factory or deps.session_factory,
    )
    with bypass_result_caches():
        return await pipeline.run(
            payload, principal, AUTOMATION_TRANSPORT, CollectingEmitter(), scope, None
        )
