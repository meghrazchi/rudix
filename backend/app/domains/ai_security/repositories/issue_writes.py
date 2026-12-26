"""Opens and updates issues from detections (R19-03)."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from uuid import UUID, uuid4

from sqlalchemy import func, insert, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai_security.detectors.base import EventFact
from app.models.ai_security import UNRESOLVED_STATUSES, AiSecurityIssue, AiSecurityIssueEvent
from app.models.user import User

_UNRESOLVED = [status.value for status in UNRESOLVED_STATUSES]


class IssueWriteRepository:
    async def unresolved(
        self, session: AsyncSession, *, organization_id: UUID, policy_id: UUID, key: str
    ) -> AiSecurityIssue | None:
        """The unresolved issue for the key, locked against a concurrent status change."""
        stmt = (
            select(AiSecurityIssue)
            .where(
                AiSecurityIssue.organization_id == organization_id,
                AiSecurityIssue.policy_id == policy_id,
                AiSecurityIssue.correlation_key == key,
                AiSecurityIssue.status.in_(_UNRESOLVED),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def existing_user(self, session: AsyncSession, user_id: UUID | None) -> UUID | None:
        """``user_id`` while the account exists, locked against its deletion until the commit."""
        if user_id is None:
            return None
        stmt = select(User.id).where(User.id == user_id).with_for_update(read=True, key_share=True)
        found: UUID | None = await session.scalar(stmt)
        return found

    async def link_count(self, session: AsyncSession, issue_id: UUID) -> int:
        stmt = select(func.count(AiSecurityIssueEvent.id)).where(
            AiSecurityIssueEvent.issue_id == issue_id
        )
        return int(await session.scalar(stmt) or 0)

    async def linked(
        self, session: AsyncSession, issue_id: UUID, event_ids: Collection[UUID]
    ) -> set[UUID]:
        stmt = select(AiSecurityIssueEvent.event_id).where(
            AiSecurityIssueEvent.issue_id == issue_id, AiSecurityIssueEvent.event_id.in_(event_ids)
        )
        return set((await session.execute(stmt)).scalars().all())

    async def link(
        self, session: AsyncSession, issue: AiSecurityIssue, events: Sequence[EventFact]
    ) -> None:
        if events:
            await session.execute(
                insert(AiSecurityIssueEvent),
                [
                    {
                        "id": uuid4(),
                        "organization_id": issue.organization_id,
                        "issue_id": issue.id,
                        "event_id": event.id,
                        "event_sequence": event.sequence,
                        "event_occurred_at": event.occurred_at,
                    }
                    for event in events
                ],
            )
