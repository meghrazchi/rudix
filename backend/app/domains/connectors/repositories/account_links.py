"""Stored account links, and the single use of a link's sign-in state."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import CursorResult, and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.auth.source_access import SourceAccessPolicy
from app.domains.connectors.schemas.access import AccessPrincipalKind
from app.models.connector import ConnectorConnection, ConnectorProvider
from app.models.connector_access import ExternalPrincipal
from app.models.connector_account_link import ConnectorAccountLink
from app.models.connector_credential import ConnectorCredential, ConnectorOAuthState
from app.models.enums import ConnectorConnectionStatus
from app.models.organization_member import OrganizationMember
from app.models.user import User


@dataclass(frozen=True)
class MemberSource:
    connection: ConnectorConnection
    linked_at: datetime | None
    matched_by_address: bool


class AccountLinkRepository:
    async def sources_of(
        self, session: AsyncSession, *, organization_id: UUID, user_id: UUID
    ) -> list[MemberSource]:
        """Sources whose permissions Rudix follows, and any other the member linked."""
        by_address = (
            select(ExternalPrincipal.id)
            .join(User, func.lower(User.email) == ExternalPrincipal.email)
            .where(
                User.id == user_id,
                ExternalPrincipal.organization_id == organization_id,
                ExternalPrincipal.connection_id == ConnectorConnection.id,
                ExternalPrincipal.kind == AccessPrincipalKind.user.value,
            )
            .exists()
        )
        rows = await session.execute(
            select(ConnectorConnection, ConnectorAccountLink.linked_at, by_address)
            .options(selectinload(ConnectorConnection.provider))
            .outerjoin(
                ConnectorAccountLink,
                and_(
                    ConnectorAccountLink.connection_id == ConnectorConnection.id,
                    ConnectorAccountLink.user_id == user_id,
                ),
            )
            .where(
                ConnectorConnection.organization_id == organization_id,
                or_(
                    ConnectorAccountLink.id.is_not(None),
                    and_(
                        ConnectorConnection.status != ConnectorConnectionStatus.revoked.value,
                        ConnectorConnection.source_access_policy
                        == SourceAccessPolicy.enforced.value,
                    ),
                ),
            )
            .order_by(func.lower(ConnectorConnection.display_name), ConnectorConnection.id)
        )
        return [
            MemberSource(connection, linked_at, bool(matched))
            for connection, linked_at, matched in rows
        ]

    async def live_connections(
        self, session: AsyncSession, *, organization_id: UUID, provider_key: str
    ) -> list[tuple[ConnectorConnection, dict[str, Any] | None]]:
        """Connections of a provider that are not disconnected, with what is kept from their
        current sign-in."""
        rows = await session.execute(
            select(ConnectorConnection, ConnectorCredential.id, ConnectorCredential.metadata_json)
            .join(ConnectorProvider, ConnectorProvider.id == ConnectorConnection.provider_id)
            .outerjoin(
                ConnectorCredential,
                and_(
                    ConnectorCredential.connection_id == ConnectorConnection.id,
                    ConnectorCredential.is_current.is_(True),
                ),
            )
            .where(
                ConnectorConnection.organization_id == organization_id,
                ConnectorConnection.status != ConnectorConnectionStatus.revoked.value,
                ConnectorProvider.key == provider_key,
            )
            .order_by(ConnectorConnection.id)
        )
        return [
            (connection, dict(metadata or {}) if credential_id is not None else None)
            for connection, credential_id, metadata in rows
        ]

    async def get(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID, user_id: UUID
    ) -> ConnectorAccountLink | None:
        link: ConnectorAccountLink | None = await session.scalar(
            select(ConnectorAccountLink).where(
                ConnectorAccountLink.organization_id == organization_id,
                ConnectorAccountLink.connection_id == connection_id,
                ConnectorAccountLink.user_id == user_id,
            )
        )
        return link

    async def add(self, session: AsyncSession, link: ConnectorAccountLink) -> bool:
        """False when the member or the account of the source has a link here already."""
        try:
            async with session.begin_nested():
                session.add(link)
        except IntegrityError:
            return False
        return True

    async def remove(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID, user_id: UUID
    ) -> bool:
        return bool(
            await self._delete(
                session,
                organization_id=organization_id,
                connection_id=connection_id,
                user_id=user_id,
            )
        )

    async def remove_all(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID
    ) -> int:
        return await self._delete(
            session, organization_id=organization_id, connection_id=connection_id
        )

    async def _delete(self, session: AsyncSession, **match: UUID) -> int:
        result = await session.execute(delete(ConnectorAccountLink).filter_by(**match))
        assert isinstance(result, CursorResult)
        return result.rowcount

    async def count(
        self, session: AsyncSession, *, organization_id: UUID, connection_id: UUID
    ) -> int:
        """Links of people who are still members."""
        total = await session.scalar(
            select(func.count(ConnectorAccountLink.id))
            .join(
                OrganizationMember,
                and_(
                    OrganizationMember.organization_id == ConnectorAccountLink.organization_id,
                    OrganizationMember.user_id == ConnectorAccountLink.user_id,
                ),
            )
            .where(
                ConnectorAccountLink.organization_id == organization_id,
                ConnectorAccountLink.connection_id == connection_id,
            )
        )
        return int(total or 0)

    async def claim_state(
        self, session: AsyncSession, *, state_hash: str, now: datetime
    ) -> ConnectorOAuthState | None:
        """Use up an unused state that has not expired. Of two callers, only one gets it."""
        result = await session.execute(
            update(ConnectorOAuthState)
            .where(
                ConnectorOAuthState.state_hash == state_hash,
                ConnectorOAuthState.consumed_at.is_(None),
                ConnectorOAuthState.expires_at > now,
            )
            .values(consumed_at=now)
            .execution_options(synchronize_session=False)
        )
        assert isinstance(result, CursorResult)
        if result.rowcount != 1:
            return None
        state: ConnectorOAuthState | None = await session.scalar(
            select(ConnectorOAuthState)
            .where(ConnectorOAuthState.state_hash == state_hash)
            .execution_options(populate_existing=True)
        )
        return state

    async def is_active_member(
        self, session: AsyncSession, *, organization_id: UUID, user_id: UUID
    ) -> bool:
        found = await session.scalar(
            select(OrganizationMember.id)
            .join(User, User.id == OrganizationMember.user_id)
            .where(
                OrganizationMember.organization_id == organization_id,
                OrganizationMember.user_id == user_id,
                User.is_active.is_(True),
            )
        )
        return found is not None
