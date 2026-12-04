"""Schedule the rolling session summary from the persist stage (1.2.0, R12-09).

With ``CHAT_HISTORY_MODE=condense``, every ``CHAT_HISTORY_SUMMARY_EVERY_TURNS`` turns (once the
session has more turns than the recent window) the persist transaction adds an outbox row for
``chat.history.summarize``; it is published after the commit. The dedupe key names the session
and its message count, so a retried write never schedules the same summary twice, and the task
itself only writes when the stored coverage is unchanged. Scheduling runs in a SAVEPOINT: a
failed count or outbox insert rolls back only the savepoint and is logged, so it never fails
the answer. A publish failure leaves the row to the outbox relay and never fails the answer.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from app.application import outbox
from app.application.chat.pipeline.context import ChatContext
from app.core.config import settings
from app.core.logging import log_query_event

SUMMARY_TASK_NAME = "chat.history.summarize"


def summary_due(message_count: int) -> bool:
    """True when the turn just written completes a summary interval past the recent window."""
    turns = message_count // 2
    return (
        turns > settings.chat_history_recent_turns
        and turns % settings.chat_history_summary_every_turns == 0
    )


async def enqueue_history_summary(ctx: ChatContext, db_session: Any, chat_session_id: UUID) -> bool:
    """Add the summary task to the persist transaction when one is due."""
    count = await ctx.deps.chat_history_repository.count_messages(
        db_session, chat_session_id=chat_session_id
    )
    if not summary_due(count):
        return False
    organization_id = ctx.request.organization_id
    message_id = await outbox.enqueue(
        db_session,
        organization_id=organization_id,
        task_name=SUMMARY_TASK_NAME,
        kwargs={"organization_id": str(organization_id), "chat_session_id": str(chat_session_id)},
        queue=settings.celery_task_default_queue,
        dedupe_key=f"chat-history-summary:{chat_session_id}:{count}",
    )
    return message_id is not None


async def schedule_history_summary(ctx: ChatContext, db_session: Any) -> bool:
    """``enqueue_history_summary`` in a SAVEPOINT; a failure is logged, never raised."""
    chat_session_id = ctx.ids.chat_session_id
    if settings.chat_history_mode != "condense" or chat_session_id is None:
        return False
    try:
        async with db_session.begin_nested():
            return await enqueue_history_summary(ctx, db_session, chat_session_id)
    except Exception as exc:
        log_query_event(
            event="query.history.summary_schedule_failed",
            organization_id=ctx.request.principal.organization_id,
            user_id=ctx.request.principal.user_id,
            job_id=ctx.job_id,
            error=exc.__class__.__name__,
        )
        return False


async def publish_history_summary(ctx: ChatContext, db_session: Any) -> None:
    """Publish what the persist transaction enqueued; errors are logged, never raised."""
    if settings.chat_history_mode != "condense":
        return
    try:
        await outbox.publish_after_commit(db_session)
    except Exception as exc:
        log_query_event(
            event="query.history.summary_publish_failed",
            organization_id=ctx.request.principal.organization_id,
            user_id=ctx.request.principal.user_id,
            job_id=ctx.job_id,
            error=exc.__class__.__name__,
        )
