"""Chat history tasks (1.2.0, R12-09).

``chat.history.summarize`` (default queue): enqueued through the outbox by the chat persist
stage every ``CHAT_HISTORY_SUMMARY_EVERY_TURNS`` turns with ``CHAT_HISTORY_MODE=condense``.
``RudixTask`` binds the task to its ``organization_id`` kwarg, so every session it opens runs
under that tenant; the workflow also filters by organization, so a session id from another
organization is never read. Idempotent (``app.application.chat.history_summary``); task
arguments are ids only, never conversation text.
"""

from __future__ import annotations

from uuid import UUID

from app.application.chat.history_summary import summarize_session
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask
from app.workers.celery_app import celery_app

SUMMARIZE_TASK_NAME = "chat.history.summarize"


@celery_app.task(name=SUMMARIZE_TASK_NAME, bind=True, base=RudixTask, ignore_result=True)
def summarize_chat_history_task(
    self: RudixTask, *, organization_id: str, chat_session_id: str
) -> dict[str, str]:
    """Fold the turns older than the recent window into the session summary."""
    outcome = run_async(
        summarize_session(
            organization_id=UUID(organization_id),
            chat_session_id=UUID(chat_session_id),
        )
    )
    return {"outcome": outcome}
