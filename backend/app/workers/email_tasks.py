"""Celery tasks for transactional email delivery.

A message is sent once: the id of the task is the id of its delivery log row, and a repeated
task finds that row. Only a failed attempt is retried, never a message that was switched off,
opted out of, or refused for good. Logs and exceptions carry ids and the event type, no address.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy.exc import InterfaceError, OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.domains.email.services.email_service import EmailOutcome
from app.workers.async_runtime import run_async
from app.workers.base_task import RudixTask, TransientTaskError
from app.workers.celery_app import celery_app

_logger = get_logger("worker.email")

# Shared by every task that sends one message.
SEND_OPTIONS: dict[str, Any] = {
    "bind": True,
    "base": RudixTask,
    "max_retries": 3,
    "default_retry_delay": 30,
    "autoretry_for": (TransientTaskError,),
    "retry_backoff": 30,
    "retry_backoff_max": 240,
    # Without jitter the attempts span more than one ``ATTEMPT_TIMEOUT``.
    "retry_jitter": False,
    "ignore_result": True,
}


def message_id_of(task_id: str | None) -> UUID:
    """The same id for every attempt of one task."""
    try:
        return UUID(str(task_id))
    except ValueError:
        return uuid4()


async def _in_session(send: Callable[[AsyncSession], Awaitable[EmailOutcome | None]]) -> Any:
    from app.db.session import SessionLocal

    async with SessionLocal() as session:
        outcome = await send(session)
        # What was sent or failed is committed; anything else leaves no trace.
        await session.rollback()
        return outcome


def run_send(
    send: Callable[[AsyncSession], Awaitable[EmailOutcome | None]],
    *,
    event_type: str,
    organization_id: str,
    message_id: str,
) -> EmailOutcome | None:
    """Run one attempt; raises ``TransientTaskError`` only when another one can help."""
    context = {
        "event_type": event_type,
        "organization_id": organization_id,
        "message_id": message_id,
    }
    try:
        outcome: EmailOutcome | None = run_async(_in_session(send))
    except (OperationalError, InterfaceError, OSError) as exc:
        _logger.warning("email.task.unavailable", error_type=type(exc).__name__, **context)
        raise TransientTaskError(f"email delivery interrupted: {event_type}") from None
    except Exception as exc:
        # The text of an exception can hold an address (a refused SQL statement does).
        _logger.warning("email.task.unexpected_error", error_type=type(exc).__name__, **context)
        return None
    if outcome is not None and outcome.should_retry:
        raise TransientTaskError(f"email not delivered yet: {event_type}")
    return outcome


async def _send_email_async(
    session: AsyncSession,
    *,
    organization_id: str,
    user_id: str,
    recipient_email: str,
    event_type: str,
    template_name: str,
    template_context: dict[str, Any],
    subject: str,
    message_id: UUID,
) -> EmailOutcome:
    from app.domains.email.services.email_service import EmailService
    from app.models.enums import EmailEventType

    return await EmailService().deliver(
        session,
        organization_id=UUID(organization_id),
        user_id=UUID(user_id),
        recipient_email=recipient_email,
        event_type=EmailEventType(event_type),
        template_name=template_name,
        template_context=template_context,
        subject=subject,
        message_id=message_id,
    )


@celery_app.task(name="app.workers.email_tasks.send_transactional_email", **SEND_OPTIONS)
def send_transactional_email(
    self: Any,
    *,
    organization_id: str,
    user_id: str,
    recipient_email: str,
    event_type: str,
    template_name: str,
    template_context: dict[str, Any],
    subject: str,
) -> None:
    """Dispatch a single transactional email. Retried on provider failure."""
    message_id = message_id_of(self.request.id)

    async def send(session: AsyncSession) -> EmailOutcome:
        return await _send_email_async(
            session,
            organization_id=organization_id,
            user_id=user_id,
            recipient_email=recipient_email,
            event_type=event_type,
            template_name=template_name,
            template_context=template_context,
            subject=subject,
            message_id=message_id,
        )

    run_send(
        send,
        event_type=event_type,
        organization_id=organization_id,
        message_id=str(message_id),
    )


def dispatch_email(
    *,
    organization_id: str,
    user_id: str,
    recipient_email: str,
    event_type: str,
    template_name: str,
    template_context: dict[str, Any],
    subject: str,
) -> None:
    """Non-blocking helper: enqueues the email task. Silently swallows dispatch errors."""
    from app.core.config import settings
    from app.core.metrics_email import record_email_message

    if not settings.email_enabled:
        return

    try:
        send_transactional_email.apply_async(
            kwargs={
                "organization_id": organization_id,
                "user_id": user_id,
                "recipient_email": recipient_email,
                "event_type": event_type,
                "template_name": template_name,
                "template_context": template_context,
                "subject": subject,
            }
        )
    except Exception as exc:
        _logger.warning(
            "email.task.dispatch_failed",
            event_type=event_type,
            user_id=user_id,
            error_type=type(exc).__name__,
        )
        record_email_message(event_type, "queue_failed")
        return
    record_email_message(event_type, "queued")
    _logger.info("email.task.queued", event_type=event_type, organization_id=organization_id)
