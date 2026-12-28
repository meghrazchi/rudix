"""Update the rolling summary of one chat session (1.2.0, R12-09).

Run by the ``chat.history.summarize`` task inside the task's tenant binding. Steps:

1. Read the session (in the task's organization only) and only the messages between the
   stored coverage and the recent window; those turns are new. Nothing new: ``up_to_date``.
   A turn before the window cites a document kept from the assistant: ``restricted``, no
   model is called.
2. Resolve the ``summary`` stage profile (the helper model, else the chat model) and close
   the session, so no connection is held during the model call.
3. Fold the new turns into the summary, then write it only if the stored coverage is still
   the one read (``conflict`` otherwise), with one ``chat.history_summary`` usage event in
   the same transaction.

Every completed model call is billed once: when the call returned usage but the run ends as
``conflict`` (the coverage moved) or ``failed`` (an empty reply), the usage event is written
alone in a short transaction with ``metadata.outcome`` set, and no summary is written.

Idempotent: a retry or a duplicate task finds the coverage moved and writes no summary; a
usage event is written once per completed model call, never twice for one call. Logs carry
ids, counts, and outcome codes only.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.llm_call_context import llm_usage_ledger
from app.core.logging import get_logger
from app.core.metrics_chat_history import record_chat_history_summary
from app.db.session import SessionLocal
from app.domains.admin.repositories.usage import UsageRepository
from app.domains.ai.profile.schemas import ResolvedTaskProfile, TaskType
from app.domains.ai.profile.service import (
    resolve_task_profile_cached,
    resolve_utility_profile_cached,
)
from app.domains.chat.repositories.history import ChatHistoryRepository, pair_turns
from app.domains.chat.services.aux_llm import AuxCallUsage
from app.domains.chat.services.aux_stage_routing import profile_for_stage
from app.domains.chat.services.session_summary_service import SessionSummaryService

logger = get_logger("events.chat.history_summary")

SUMMARY_EVENT_TYPE = "chat.history_summary"


async def _summary_profile(db: Any, organization_id: UUID) -> ResolvedTaskProfile | None:
    chat_profile = await resolve_task_profile_cached(
        db, organization_id=organization_id, task_type=TaskType.chat
    )
    utility = await resolve_utility_profile_cached(
        db, organization_id=organization_id, chat_profile=chat_profile
    )
    return profile_for_stage(
        "summary", chat=chat_profile, utility=utility, overrides=settings.aux_stage_task_types
    )


async def summarize_session(
    *,
    organization_id: UUID,
    chat_session_id: UUID,
    session_factory: Callable[[], Any] = SessionLocal,
    repository: ChatHistoryRepository | None = None,
    service: SessionSummaryService | None = None,
    usage_repository: UsageRepository | None = None,
) -> str:
    """Return the outcome code: ``updated``, ``up_to_date``, ``conflict``,
    ``session_missing``, ``restricted``, or ``failed``."""
    repo = repository or ChatHistoryRepository()
    outcome = await _summarize(
        repo,
        service or SessionSummaryService(),
        usage_repository or UsageRepository(),
        session_factory,
        organization_id,
        chat_session_id,
    )
    record_chat_history_summary(outcome)
    logger.info(
        "chat.history_summary.completed",
        organization_id=str(organization_id),
        chat_session_id=str(chat_session_id),
        outcome=outcome,
    )
    return outcome


async def _summarize(
    repo: ChatHistoryRepository,
    service: SessionSummaryService,
    usage_repository: UsageRepository,
    session_factory: Callable[[], Any],
    organization_id: UUID,
    chat_session_id: UUID,
) -> str:
    async with session_factory() as db:
        source = await repo.load_summary_source(
            db,
            chat_session_id=chat_session_id,
            organization_id=organization_id,
            recent_messages=settings.chat_history_recent_turns * 2,
        )
        if source is None:
            return "session_missing"
        end = source.end_count
        if end <= source.covered_count:
            return "up_to_date"
        if source.restricted:
            return "restricted"
        profile = await _summary_profile(db, organization_id)
        await db.commit()
    new_turns = pair_turns(source.messages)
    summarized = end - source.covered_count
    with llm_usage_ledger():
        result = await service.summarize(source.summary, new_turns, resolved_profile=profile)
        usage = result.usage
        if result.summary is None:
            outcome = "failed"
        else:
            # A summary only comes from a completed call, which always reports usage.
            assert usage is not None
            async with session_factory() as db:
                stored = await repo.store_summary(
                    db,
                    chat_session_id=chat_session_id,
                    organization_id=organization_id,
                    expected_count=source.covered_count,
                    summary=result.summary,
                    covered_count=end,
                )
                if stored:
                    await _record_usage(
                        db, usage_repository, organization_id, source.user_id, usage, summarized
                    )
                    await db.commit()
                    return "updated"
                await db.rollback()
            outcome = "conflict"
        if usage is not None:
            # The call completed and spent tokens; bill it even though nothing is stored.
            async with session_factory() as db:
                await _record_usage(
                    db,
                    usage_repository,
                    organization_id,
                    source.user_id,
                    usage,
                    summarized,
                    outcome=outcome,
                )
                await db.commit()
    return outcome


async def _record_usage(
    db: Any,
    usage_repository: UsageRepository,
    organization_id: UUID,
    user_id: UUID | None,
    usage: AuxCallUsage,
    summarized: int,
    *,
    outcome: str | None = None,
) -> None:
    metadata: dict[str, Any] = {"stage": "summary", "messages_summarized": summarized}
    if outcome is not None:
        metadata["outcome"] = outcome
    await usage_repository.create_usage_event(
        db,
        organization_id=organization_id,
        user_id=user_id,
        event_type=SUMMARY_EVENT_TYPE,
        model_name=usage.model_name,
        input_tokens=usage.prompt_tokens,
        output_tokens=usage.completion_tokens,
        cost_usd=usage.cost_usd,
        provider_key=usage.provider_key,
        task_type="utility",
        metadata=metadata,
    )
