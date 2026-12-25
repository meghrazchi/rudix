"""Reads and triage writes of issues (R19-04); every query names the organization."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_security import AiSecurityIssue, AiSecurityIssueNote
from app.models.document import Document
from app.models.organization_member import OrganizationMember
from app.models.user import User
from app.shared.pagination import CursorValue, apply_keyset

ISSUE_SORT = "ai_security.issues.last_seen_at.desc"
_SORT_COLUMNS = (AiSecurityIssue.last_seen_at, AiSecurityIssue.id)


@dataclass(frozen=True)
class IssueFilters:
    statuses: Sequence[str] = ()
    severities: Sequence[str] = ()
    threat_type: str | None = None
    policy_id: UUID | None = None
    agent_run_id: UUID | None = None
    seen_from: datetime | None = None
    seen_to: datetime | None = None


class IssueRepository:
    async def list_page(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        filters: IssueFilters,
        keyset: Sequence[CursorValue] | None,
        limit: int,
    ) -> list[AiSecurityIssue]:
        issue = AiSecurityIssue
        stmt = select(issue).where(issue.organization_id == organization_id)
        if filters.statuses:
            stmt = stmt.where(issue.status.in_(filters.statuses))
        if filters.severities:
            stmt = stmt.where(issue.severity.in_(filters.severities))
        if filters.threat_type is not None:
            stmt = stmt.where(issue.threat_type == filters.threat_type)
        if filters.policy_id is not None:
            stmt = stmt.where(issue.policy_id == filters.policy_id)
        if filters.agent_run_id is not None:
            stmt = stmt.where(issue.agent_run_id == filters.agent_run_id)
        if filters.seen_from is not None:
            stmt = stmt.where(issue.last_seen_at >= filters.seen_from)
        if filters.seen_to is not None:
            stmt = stmt.where(issue.last_seen_at < filters.seen_to)
        if keyset is not None:
            stmt = apply_keyset(stmt, _SORT_COLUMNS, True, keyset)
        stmt = stmt.order_by(issue.last_seen_at.desc(), issue.id.desc()).limit(limit)
        return list((await session.execute(stmt)).scalars().all())

    async def get(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        issue_id: UUID,
        for_update: bool = False,
    ) -> AiSecurityIssue | None:
        stmt = select(AiSecurityIssue).where(
            AiSecurityIssue.organization_id == organization_id, AiSecurityIssue.id == issue_id
        )
        if for_update:
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        return (await session.execute(stmt)).scalar_one_or_none()

    async def names(
        self, session: AsyncSession, *, organization_id: UUID, user_ids: Collection[UUID]
    ) -> dict[UUID, str | None]:
        """Display names of users of this organization (past members included)."""
        if not user_ids:
            return {}
        member = select(OrganizationMember.user_id).where(
            OrganizationMember.organization_id == organization_id
        )
        rows = await session.execute(
            select(User.id, User.display_name).where(
                User.id.in_(user_ids),
                (User.organization_id == organization_id) | User.id.in_(member),
            )
        )
        return {user_id: name for user_id, name in rows.all()}

    async def is_member(
        self, session: AsyncSession, *, organization_id: UUID, user_id: UUID
    ) -> bool:
        stmt = (
            select(OrganizationMember.id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
                User.is_active.is_(True),
            )
            .limit(1)
        )
        return (await session.execute(stmt)).first() is not None

    async def documents(
        self, session: AsyncSession, *, organization_id: UUID, document_ids: Collection[UUID]
    ) -> list[Document]:
        if not document_ids:
            return []
        stmt = (
            select(Document)
            .where(Document.organization_id == organization_id, Document.id.in_(document_ids))
            .order_by(Document.filename, Document.id)
        )
        return list((await session.execute(stmt)).scalars().all())

    async def notes(
        self, session: AsyncSession, issue: AiSecurityIssue, *, limit: int
    ) -> list[AiSecurityIssueNote]:
        """The newest ``limit`` notes, oldest first."""
        note = AiSecurityIssueNote
        stmt = (
            select(note)
            .where(note.organization_id == issue.organization_id, note.issue_id == issue.id)
            .order_by(note.created_at.desc(), note.id.desc())
            .limit(limit)
        )
        return list(reversed((await session.execute(stmt)).scalars().all()))

    async def note_count(self, session: AsyncSession, issue: AiSecurityIssue) -> int:
        note = AiSecurityIssueNote
        stmt = select(func.count(note.id)).where(
            note.organization_id == issue.organization_id, note.issue_id == issue.id
        )
        return int(await session.scalar(stmt) or 0)
