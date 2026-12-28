"""What enforcing source access means for one connection, before and after switching (C0a)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import case, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.source_access import count_readable_documents
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.connectors.audit import ConnectorAuditAction
from app.domains.connectors.repositories.account_links import AccountLinkRepository
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.access import (
    AccessPrincipalKind,
    ItemAccessMode,
    SourceAccessPolicy,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    default_provider_registry,
)
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_access import ExternalItemAccess, ExternalPrincipal
from app.models.connector_account_link import ConnectorAccountLink
from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.organization_member import OrganizationMember
from app.models.user import User

_BYPASS_ROLES = ("owner", "admin")


class ConnectionNotFoundError(LookupError):
    """The connection does not exist in this organization."""


@dataclass(frozen=True)
class MemberAccess:
    user_id: UUID
    name: str | None
    email: str
    readable_documents: int


@dataclass(frozen=True)
class AccessReport:
    policy: str
    documents: int
    documents_by_mode: dict[str, int]
    people: int
    people_matched: int
    groups: int
    groups_never_read: int
    oldest_group_read_at: datetime | None
    members: list[MemberAccess]
    members_total: int
    # Members who linked their own account of the source.
    people_linked: int
    # The source lets members prove which account is theirs.
    offers_links: bool


class SourceAccessService:
    def __init__(
        self,
        *,
        repository: ConnectorRepository | None = None,
        audit_service: AuditLogService | None = None,
        provider_registry: ProviderRegistry | None = None,
    ) -> None:
        self.provider_registry = provider_registry or default_provider_registry
        self.repository = repository or ConnectorRepository()
        self.audit_service = audit_service or AuditLogService()
        self.links = AccountLinkRepository()

    async def _connection(
        self, session: AsyncSession, organization_id: UUID, connection_id: UUID
    ) -> ConnectorConnection:
        connection = await self.repository.get_connection(
            session, organization_id=organization_id, connection_id=connection_id
        )
        if connection is None:
            raise ConnectionNotFoundError("connector connection not found")
        return connection

    async def set_policy(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        policy: SourceAccessPolicy,
        user_id: UUID,
    ) -> None:
        connection = await self._connection(session, organization_id, connection_id)
        previous = connection.source_access_policy
        if previous == policy.value:
            return
        connection.source_access_policy = policy.value
        await self.audit_service.record(
            session,
            organization_id=organization_id,
            user_id=user_id,
            action=ConnectorAuditAction.source_permission_changed.value,
            resource_type="connector_connection",
            resource_id=connection_id,
            metadata={"previous_policy": previous, "policy": policy.value},
        )

    async def report(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        connection_id: UUID,
        limit: int,
        offset: int,
    ) -> AccessReport:
        connection = await self._connection(session, organization_id, connection_id)
        by_mode = await self._documents(session, organization_id, connection_id)
        people, people_matched, groups, never_read, oldest = await self._principals(
            session, organization_id, connection_id
        )
        members, total = await self._members(
            session, organization_id, connection_id, limit=limit, offset=offset
        )
        registration = self.provider_registry.get(connection.provider.key)
        return AccessReport(
            policy=connection.source_access_policy,
            documents=sum(by_mode.values()),
            documents_by_mode=by_mode,
            people=people,
            people_matched=people_matched,
            groups=groups,
            groups_never_read=never_read,
            oldest_group_read_at=oldest,
            members=members,
            members_total=total,
            people_linked=await self.links.count(
                session, organization_id=organization_id, connection_id=connection_id
            ),
            offers_links=registration is not None and registration.account_link is not None,
        )

    async def _documents(
        self, session: AsyncSession, organization_id: UUID, connection_id: UUID
    ) -> dict[str, int]:
        mode = func.coalesce(ExternalItemAccess.mode, ItemAccessMode.unknown.value)
        rows = await session.execute(
            select(mode, func.count(Document.id))
            .select_from(ExternalItem)
            .join(Document, Document.connector_external_item_id == ExternalItem.id)
            .outerjoin(ExternalItemAccess, ExternalItemAccess.external_item_id == ExternalItem.id)
            .where(
                ExternalItem.organization_id == organization_id,
                ExternalItem.connection_id == connection_id,
                ExternalItem.deleted_at.is_(None),
                Document.status != DocumentStatus.deleted.value,
            )
            .group_by(mode)
        )
        return {item.value: 0 for item in ItemAccessMode} | {key: total for key, total in rows}

    async def _principals(
        self, session: AsyncSession, organization_id: UUID, connection_id: UUID
    ) -> tuple[int, int, int, int, datetime | None]:
        is_group = ExternalPrincipal.kind == AccessPrincipalKind.group.value
        by_address = (
            select(User.id)
            .join(OrganizationMember, OrganizationMember.user_id == User.id)
            .where(
                OrganizationMember.organization_id == organization_id,
                func.lower(User.email) == ExternalPrincipal.email,
            )
            .exists()
        )
        by_link = (
            select(ConnectorAccountLink.id)
            .where(
                ConnectorAccountLink.organization_id == organization_id,
                ConnectorAccountLink.connection_id == ExternalPrincipal.connection_id,
                ConnectorAccountLink.provider_user_id == ExternalPrincipal.provider_id,
            )
            .exists()
        )
        matched = or_(by_address, by_link)

        def count(condition: Any) -> Any:
            return func.coalesce(func.sum(case((condition, 1), else_=0)), 0)

        row = (
            await session.execute(
                select(
                    count(~is_group),
                    count(~is_group & matched),
                    count(is_group),
                    count(is_group & ExternalPrincipal.members_synced_at.is_(None)),
                    func.min(ExternalPrincipal.members_synced_at),
                ).where(
                    ExternalPrincipal.organization_id == organization_id,
                    ExternalPrincipal.connection_id == connection_id,
                )
            )
        ).one()
        return int(row[0]), int(row[1]), int(row[2]), int(row[3]), row[4]

    async def _members(
        self,
        session: AsyncSession,
        organization_id: UUID,
        connection_id: UUID,
        *,
        limit: int,
        offset: int,
    ) -> tuple[list[MemberAccess], int]:
        """Members whose view the source would decide (owners and admins see everything)."""
        conditions = (
            OrganizationMember.organization_id == organization_id,
            OrganizationMember.role.not_in(_BYPASS_ROLES),
            User.is_active.is_(True),
        )
        base = select(User.id, User.display_name, User.email).join(
            OrganizationMember, OrganizationMember.user_id == User.id
        )
        total = await session.scalar(
            select(func.count()).select_from(base.where(*conditions).subquery())
        )
        rows = await session.execute(
            base.where(*conditions).order_by(User.email).limit(limit).offset(offset)
        )
        members = []
        for user_id, name, email in rows.all():
            readable = await count_readable_documents(
                session,
                organization_id=organization_id,
                user_id=user_id,
                email=email,
                connection_id=connection_id,
            )
            members.append(MemberAccess(user_id, name, email, readable))
        return members, int(total or 0)
