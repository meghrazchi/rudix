"""Retention of activity events and issues per organization (D29)."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_activity import AiActivityEvent, AiSecurityEngineState, OrgAiSecuritySettings
from app.models.ai_content import ContentFinding
from app.models.ai_security import AiSecurityIssue
from app.models.organization import Organization
from app.models.outbox import OutboxMessage


class RetentionRepository:
    async def next_organizations(
        self, session: AsyncSession, *, run_started: datetime, limit: int
    ) -> list[tuple[UUID, int | None, int | None]]:
        """``(organization, event days, issue days)`` of those this run has not reached yet,
        the longest waiting first; None = default."""
        state = AiSecurityEngineState
        own = OrgAiSecuritySettings
        stmt = (
            select(state.organization_id, own.event_retention_days, own.issue_retention_days)
            .outerjoin(own, own.organization_id == state.organization_id)
            .where(or_(state.purged_at.is_(None), state.purged_at < run_started))
            .order_by(state.purged_at.asc().nulls_first(), state.organization_id)
            .limit(limit)
        )
        return [(row[0], row[1], row[2]) for row in (await session.execute(stmt)).all()]

    async def mark_purged(
        self, session: AsyncSession, *, organization_id: UUID, at: datetime
    ) -> None:
        state = AiSecurityEngineState
        await session.execute(
            update(state)
            .where(state.organization_id == organization_id)
            # ``updated_at`` measures the age of waiting activity; retention is no progress.
            .values(purged_at=at, updated_at=state.updated_at)
            .execution_options(synchronize_session=False)
        )

    async def next_event_owner(
        self, session: AsyncSession, *, after: UUID | None
    ) -> tuple[UUID, bool] | None:
        """The next organization id that has events, and whether the organization exists.

        One index lookup per organization, so the whole table is never read.
        """
        event = AiActivityEvent
        stmt = select(event.organization_id).order_by(event.organization_id).limit(1)
        if after is not None:
            stmt = stmt.where(event.organization_id > after)
        owner = await session.scalar(stmt)
        if owner is None:
            return None
        found = await session.scalar(select(Organization.id).where(Organization.id == owner))
        return owner, found is not None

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

    async def delete_findings(
        self, session: AsyncSession, *, organization_id: UUID, cutoff: datetime, limit: int
    ) -> int:
        """Delete up to ``limit`` findings that no scan has seen since ``cutoff``."""
        finding = ContentFinding
        ids = (
            (
                await session.execute(
                    select(finding.id)
                    .where(
                        finding.organization_id == organization_id, finding.last_seen_at < cutoff
                    )
                    .order_by(finding.last_seen_at)
                    .limit(limit)
                )
            )
            .scalars()
            .all()
        )
        if ids:
            await session.execute(
                delete(finding)
                .where(finding.organization_id == organization_id, finding.id.in_(ids))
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
