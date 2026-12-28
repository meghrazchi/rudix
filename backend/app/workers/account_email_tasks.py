"""Celery task that sends one account email (``app.domains.email.account``)."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.core.metrics_email import record_email_message
from app.domains.email.account.catalog import MESSAGES
from app.domains.email.services.email_service import EmailOutcome
from app.workers.celery_app import celery_app
from app.workers.email_tasks import SEND_OPTIONS, run_send

SEND_ACCOUNT_EMAIL_TASK = "app.workers.account_email_tasks.send_account_email"

_logger = get_logger("worker.account_email")


@celery_app.task(name=SEND_ACCOUNT_EMAIL_TASK, **SEND_OPTIONS)
def send_account_email(
    self: Any,
    *,
    message_id: str,
    kind: str,
    organization_id: str,
    occurred_at: str,
    details: dict[str, str] | None = None,
    user_id: str | None = None,
    recipient: dict[str, str | None] | None = None,
) -> None:
    """Look up the reader, render in their language, and send once."""
    spec = MESSAGES.get(kind)
    if spec is None:
        # Queued by a newer release: this worker has no words for it.
        _logger.warning("account_email.unknown_kind", organization_id=organization_id)
        return

    async def send(session: AsyncSession) -> EmailOutcome | None:
        from app.domains.email.account.delivery import AccountEmailRequest, deliver_account_email

        request = AccountEmailRequest(
            message_id=UUID(message_id),
            kind=kind,
            organization_id=UUID(organization_id),
            user_id=UUID(user_id) if user_id else None,
            occurred_at=occurred_at,
            details=details or {},
            recipient=recipient,
        )
        outcome = await deliver_account_email(session, request)
        if outcome is None:
            record_email_message(spec.event.value, "skipped")
            _logger.info(
                "account_email.skipped",
                kind=kind,
                message_id=message_id,
                organization_id=organization_id,
            )
        return outcome

    run_send(
        send,
        event_type=spec.event.value,
        organization_id=organization_id,
        message_id=message_id,
    )
