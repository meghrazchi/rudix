"""Repository for EmailDeliveryLog records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailDeliveryLog
from app.models.enums import EmailDeliveryStatus, EmailEventType

# An attempt that has not reported back for this long was cut off (a killed worker).
ATTEMPT_TIMEOUT = timedelta(seconds=90)
Claim = Literal["claimed", "sent", "in_progress"]


@dataclass(frozen=True)
class EmailDeliveryLogFilters:
    """Optional delivery log filters (v090-C1); recipient matches exactly, ignoring case."""

    status: EmailDeliveryStatus | None = None
    event_type: EmailEventType | None = None
    recipient: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None


class EmailDeliveryRepository:
    async def claim(
        self,
        session: AsyncSession,
        *,
        message_id: UUID,
        organization_id: UUID,
        user_id: UUID | None,
        event_type: EmailEventType,
        recipient_email: str,
        subject: str,
        provider: str,
        now: datetime | None = None,
    ) -> Claim:
        """Take one attempt at a message; the log row has the id of the message.

        ``sent``: an earlier attempt delivered it. ``in_progress``: another worker is at it.
        The caller commits a claim before it sends, so a repeated task sees it.
        """
        moment = now or datetime.now(UTC)
        log = await session.get(EmailDeliveryLog, message_id, with_for_update=True)
        if log is None:
            await self.create_log(
                session,
                organization_id=organization_id,
                user_id=user_id,
                event_type=event_type,
                recipient_email=recipient_email,
                subject=subject,
                provider=provider,
                log_id=message_id,
            )
            return "claimed"
        if log.status == EmailDeliveryStatus.sent.value:
            return "sent"
        if log.status == EmailDeliveryStatus.queued.value:
            started = log.updated_at
            started = started if started.tzinfo is not None else started.replace(tzinfo=UTC)
            if moment - started < ATTEMPT_TIMEOUT:
                return "in_progress"
        log.status = EmailDeliveryStatus.queued.value
        log.attempt_count = (log.attempt_count or 0) + 1
        log.updated_at = moment
        await session.flush()
        return "claimed"

    async def create_log(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None,
        event_type: EmailEventType,
        recipient_email: str,
        subject: str,
        provider: str,
        log_id: UUID | None = None,
    ) -> UUID:
        log = EmailDeliveryLog(
            id=log_id or uuid4(),
            organization_id=organization_id,
            user_id=user_id,
            event_type=event_type.value,
            recipient_email=recipient_email,
            subject=subject,
            provider=provider,
            status=EmailDeliveryStatus.queued.value,
            attempt_count=1,
        )
        session.add(log)
        await session.flush()
        return log.id

    async def update_status(
        self,
        session: AsyncSession,
        *,
        log_id: UUID,
        status: EmailDeliveryStatus,
        provider_message_id: str | None,
        error_detail: str | None,
    ) -> None:
        await session.execute(
            update(EmailDeliveryLog)
            .where(EmailDeliveryLog.id == log_id)
            .values(
                status=status.value,
                provider_message_id=provider_message_id,
                error_detail=error_detail,
                updated_at=datetime.now(UTC),
            )
        )

    async def increment_attempt(
        self,
        session: AsyncSession,
        *,
        log_id: UUID,
    ) -> None:

        await session.execute(
            update(EmailDeliveryLog)
            .where(EmailDeliveryLog.id == log_id)
            .values(
                attempt_count=EmailDeliveryLog.attempt_count + 1,
                updated_at=datetime.now(UTC),
            )
        )

    @staticmethod
    def _log_conditions(
        organization_id: UUID, filters: EmailDeliveryLogFilters | None
    ) -> list[ColumnElement[bool]]:
        conditions: list[ColumnElement[bool]] = [
            EmailDeliveryLog.organization_id == organization_id
        ]
        if filters is None:
            return conditions
        if filters.status is not None:
            conditions.append(EmailDeliveryLog.status == filters.status.value)
        if filters.event_type is not None:
            conditions.append(EmailDeliveryLog.event_type == filters.event_type.value)
        if filters.recipient:
            conditions.append(
                func.lower(EmailDeliveryLog.recipient_email) == filters.recipient.strip().lower()
            )
        if filters.created_from is not None:
            conditions.append(EmailDeliveryLog.created_at >= filters.created_from)
        if filters.created_to is not None:
            conditions.append(EmailDeliveryLog.created_at <= filters.created_to)
        return conditions

    async def list_logs(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int = 50,
        offset: int = 0,
        filters: EmailDeliveryLogFilters | None = None,
    ) -> list[EmailDeliveryLog]:
        result = await session.execute(
            select(EmailDeliveryLog)
            .where(*self._log_conditions(organization_id, filters))
            .order_by(EmailDeliveryLog.created_at.desc(), EmailDeliveryLog.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def count_logs(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        filters: EmailDeliveryLogFilters | None = None,
    ) -> int:
        result = await session.execute(
            select(func.count(EmailDeliveryLog.id)).where(
                *self._log_conditions(organization_id, filters)
            )
        )
        return result.scalar_one()

    async def count_by_status_since(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        since: datetime,
    ) -> dict[str, int]:
        result = await session.execute(
            select(EmailDeliveryLog.status, func.count(EmailDeliveryLog.id))
            .where(
                EmailDeliveryLog.organization_id == organization_id,
                EmailDeliveryLog.created_at >= since,
            )
            .group_by(EmailDeliveryLog.status)
        )
        return {str(status): int(count) for status, count in result.all()}
