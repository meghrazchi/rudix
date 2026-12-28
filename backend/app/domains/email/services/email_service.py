"""Core transactional email service."""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum
from typing import TypedDict
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_email import EmailMessageStatus, record_email_message
from app.domains.email.account.catalog import MANDATORY_EVENTS, message_name
from app.domains.email.account.texts import language_of_preferences
from app.domains.email.providers.base import AbstractEmailProvider, EmailMessage
from app.domains.email.providers.factory import build_email_provider
from app.domains.email.repositories.email_delivery import EmailDeliveryRepository
from app.domains.email.repositories.notification_preferences import (
    NotificationPreferencesRepository,
)
from app.domains.email.safe_text import is_single_address
from app.domains.email.services.template_service import RenderedEmail, render_email
from app.models.enums import EmailDeliveryStatus, EmailEventType
from app.models.user import User

_logger = get_logger("email.service")

# Security and account event types that may not be opted out of.
_MANDATORY_EVENT_TYPES: frozenset[EmailEventType] = MANDATORY_EVENTS | {
    EmailEventType.security_alert
}
# Stands in the delivery log for the address of an account that no longer exists.
DELETED_RECIPIENT = "(deleted account)"


class EmailOutcome(StrEnum):
    sent = "sent"
    # Nothing went out, and trying again would not change that.
    disabled = "disabled"
    opted_out = "opted_out"
    already_sent = "already_sent"
    refused = "refused"
    # Worth another attempt.
    failed = "failed"
    in_progress = "in_progress"

    @property
    def should_retry(self) -> bool:
        return self in (EmailOutcome.failed, EmailOutcome.in_progress)


_METRIC: dict[EmailOutcome, EmailMessageStatus] = {
    EmailOutcome.sent: "sent",
    EmailOutcome.disabled: "disabled",
    EmailOutcome.opted_out: "opted_out",
    EmailOutcome.already_sent: "duplicate",
    EmailOutcome.in_progress: "duplicate",
    EmailOutcome.refused: "failed",
    EmailOutcome.failed: "failed",
}


class _LogRow(TypedDict):
    organization_id: UUID
    user_id: UUID | None
    event_type: EmailEventType
    recipient_email: str
    subject: str
    provider: str


class EmailService:
    def __init__(
        self,
        provider: AbstractEmailProvider | None = None,
        delivery_repo: EmailDeliveryRepository | None = None,
        prefs_repo: NotificationPreferencesRepository | None = None,
    ) -> None:
        self._provider = provider or build_email_provider()
        self._delivery_repo = delivery_repo or EmailDeliveryRepository()
        self._prefs_repo = prefs_repo or NotificationPreferencesRepository()

    async def send_email(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        recipient_email: str,
        event_type: EmailEventType,
        template_name: str,
        template_context: dict[str, object],
        subject: str | None = None,
    ) -> bool:
        """One attempt inside the caller's transaction. Returns True when it was sent."""
        outcome = await self.deliver(
            session,
            organization_id=organization_id,
            user_id=user_id,
            recipient_email=recipient_email,
            event_type=event_type,
            template_name=template_name,
            template_context=template_context,
            subject=subject,
        )
        return outcome is EmailOutcome.sent

    async def deliver(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        recipient_email: str,
        event_type: EmailEventType,
        template_name: str,
        template_context: Mapping[str, object],
        subject: str | None = None,
        language: str | None = None,
        message_id: UUID | None = None,
        attempt_key: str | None = None,
    ) -> EmailOutcome:
        """Check the settings, render, send, and log.

        With ``message_id`` the message goes out once, however often this is called: the id is
        the id of the delivery log row, and this method commits before and after sending.
        ``attempt_key`` marks an attempt whose content differs from the earlier ones (a new
        link), so the provider does not take it for a repetition.
        """
        outcome = await self._deliver(
            session,
            organization_id=organization_id,
            user_id=user_id,
            recipient_email=recipient_email,
            event_type=event_type,
            template_name=template_name,
            template_context=template_context,
            subject=subject,
            language=language,
            message_id=message_id,
            attempt_key=attempt_key,
        )
        record_email_message(event_type.value, _METRIC[outcome])
        failed = outcome in (EmailOutcome.failed, EmailOutcome.refused)
        (_logger.warning if failed else _logger.info)(
            "email.service.finished",
            event_type=event_type.value,
            outcome=outcome.value,
            provider=self._provider.provider_name,
            organization_id=str(organization_id),
            user_id=str(user_id) if user_id else None,
            message_id=str(message_id) if message_id else None,
        )
        return outcome

    async def _deliver(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        recipient_email: str,
        event_type: EmailEventType,
        template_name: str,
        template_context: Mapping[str, object],
        subject: str | None,
        language: str | None,
        message_id: UUID | None,
        attempt_key: str | None,
    ) -> EmailOutcome:
        if not settings.email_enabled:
            return EmailOutcome.disabled
        if not is_single_address(recipient_email):
            return EmailOutcome.refused
        if event_type not in _MANDATORY_EVENT_TYPES and user_id is not None:
            if not await self._prefs_repo.is_email_enabled(
                session,
                organization_id=organization_id,
                user_id=user_id,
                event_type=event_type,
            ):
                return EmailOutcome.opted_out

        if language is None and user_id is not None and message_name(template_name) is not None:
            language = await self._language(session, user_id)
        rendered = render_email(template_name, template_context, subject=subject, language=language)

        row: _LogRow = {
            "organization_id": organization_id,
            "user_id": user_id,
            "event_type": event_type,
            "recipient_email": recipient_email if user_id is not None else DELETED_RECIPIENT,
            "subject": rendered.subject,
            "provider": self._provider.provider_name,
        }
        if message_id is None:
            log_id = await self._delivery_repo.create_log(session, **row)
        else:
            claim = await self._delivery_repo.claim(session, message_id=message_id, **row)
            if claim != "claimed":
                sent = claim == "sent"
                return EmailOutcome.already_sent if sent else EmailOutcome.in_progress
            await session.commit()
            log_id = message_id

        key = f"{log_id}-{attempt_key}" if attempt_key else str(log_id)
        result = await self._provider.send(self._message(rendered, recipient_email, key))
        await self._delivery_repo.update_status(
            session,
            log_id=log_id,
            status=(EmailDeliveryStatus.sent if result.success else EmailDeliveryStatus.failed),
            provider_message_id=result.provider_message_id,
            error_detail=result.error_detail,
        )
        if message_id is not None:
            await session.commit()
        if result.success:
            return EmailOutcome.sent
        return EmailOutcome.failed if result.retryable else EmailOutcome.refused

    @staticmethod
    def _message(rendered: RenderedEmail, recipient: str, key: str) -> EmailMessage:
        return EmailMessage(
            to_address=recipient,
            subject=rendered.subject,
            html_body=rendered.html,
            text_body=rendered.text,
            from_address=settings.email_from_address,
            from_name=settings.email_from_name,
            reply_to=settings.email_reply_to,
            idempotency_key=key,
        )

    @staticmethod
    async def _language(session: AsyncSession, user_id: UUID) -> str | None:
        stored = await session.execute(select(User.preferences_json).where(User.id == user_id))
        return language_of_preferences(stored.scalar_one_or_none())
