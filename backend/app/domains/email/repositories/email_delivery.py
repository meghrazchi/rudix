"""Repository for EmailDeliveryLog records."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.email import EmailDeliveryLog
from app.models.enums import EmailDeliveryStatus, EmailEventType


@dataclass(frozen=True)
class EmailDeliveryLogFilters:
    """Optional delivery log filters (v090-C1); recipient matches exactly, ignoring case."""

    status: EmailDeliveryStatus | None = None
    event_type: EmailEventType | None = None
    recipient: str | None = None
    created_from: datetime | None = None
    created_to: datetime | None = None


class EmailDeliveryRepository:
    async def create_log(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        event_type: EmailEventType,
        recipient_email: str,
        subject: str,
        provider: str,
    ) -> UUID:
        log = EmailDeliveryLog(
            id=uuid4(),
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
