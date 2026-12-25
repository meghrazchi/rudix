"""Retention of activity events and issues per organization (D29)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState, OrgAiSecuritySettings
from app.models.ai_security import AiSecurityIssue
from app.models.outbox import OutboxMessage


class RetentionRepository:
    async def organizations(
        self, session: AsyncSession, *, after: UUID | None, limit: int
    ) -> list[tuple[UUID, int | None, int | None]]:
        """One keyset page of ``(organization, event days, issue days)``; None = default."""
        state = AiSecurityEngineState
        own = OrgAiSecuritySettings
        stmt = (
            select(state.organization_id, own.event_retention_days, own.issue_retention_days)
            .outerjoin(own, own.organization_id == state.organization_id)
            .order_by(state.organization_id)
            .limit(limit)
        )
        if after is not None:
            stmt = stmt.where(state.organization_id > after)
        return [(row[0], row[1], row[2]) for row in (await session.execute(stmt)).all()]

    async def longest_event_window(self, session: AsyncSession, *, default: int) -> int:
        """No monthly partition may be dropped before the longest window has passed."""
        longest = await session.scalar(select(func.max(OrgAiSecuritySettings.event_retention_days)))
        return max(default, int(longest or 0))

    async def delete_events(
        self, session: AsyncSession, *, organization_id: UUID, cutoff: datetime, limit: int
    ) -> int:
        """Delete up to ``limit`` events older than ``cutoff``, oldest first."""
        event = AiActivityEvent
        rows = (
            await session.execute(
                select(event.id, event.occurred_at)
                .where(event.organization_id == organization_id, event.occurred_at < cutoff)
                .order_by(event.occurred_at)
                .limit(limit)
            )
        ).all()
        if rows:
            await session.execute(
                delete(event)
                .where(
                    event.organization_id == organization_id,
                    event.id.in_([row[0] for row in rows]),
                    # Lets PostgreSQL skip the partitions that hold none of the rows.
                    event.occurred_at >= rows[0][1],
                    event.occurred_at <= rows[-1][1],
                )
                .execution_options(synchronize_session=False)
            )
        return len(rows)

    async def delete_issues(
        self, session: AsyncSession, *, organization_id: UUID, cutoff: datetime, limit: int
    ) -> int:
        """Delete up to ``limit`` issues last seen before ``cutoff``, whatever their status;
        links and notes go with them (``ON DELETE CASCADE``)."""
        issue = AiSecurityIssue
        ids = (
            (
                await session.execute(
                    select(issue.id)
                    .where(issue.organization_id == organization_id, issue.last_seen_at < cutoff)
                    .order_by(issue.last_seen_at)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if ids:
            await session.execute(
                delete(issue)
                .where(issue.organization_id == organization_id, issue.id.in_(ids))
                .execution_options(synchronize_session=False)
            )
        return len(ids)

    async def delete_rejected_payloads(
        self, session: AsyncSession, *, task_name: str, cutoff: datetime, limit: int
    ) -> int:
        ids = (
            (
                await session.execute(
                    select(OutboxMessage.id)
                    .where(
                        OutboxMessage.status == "failed",
                        OutboxMessage.task_name == task_name,
                        OutboxMessage.created_at < cutoff,
                    )
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if ids:
            await session.execute(
                delete(OutboxMessage)
                .where(OutboxMessage.id.in_(ids))
                .execution_options(synchronize_session=False)
            )
        return len(ids)
