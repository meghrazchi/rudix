"""Persistence for organization-owned model provider keys (1.1.0, R11-02).

Only already-encrypted material reaches this layer. List queries defer
``encrypted_secret``; ``get_active`` is the one read that returns it, for the resolver.
Methods flush and never commit: the caller owns the transaction.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from app.models.provider_credential import OrgProviderCredential, OrgProviderCredentialEvent

LAST_USED_MIN_INTERVAL = timedelta(hours=1)
MAX_EVENTS_LIMIT = 200


class ProviderCredentialRepository:
    async def get_active(
        self, db_session: AsyncSession, *, organization_id: UUID, provider: str
    ) -> OrgProviderCredential | None:
        """The usable credential, with its encrypted secret. ``invalid``/``revoked`` are not."""
        stmt = select(OrgProviderCredential).where(
            OrgProviderCredential.organization_id == organization_id,
            OrgProviderCredential.provider == provider,
            OrgProviderCredential.status == "active",
        )
        return (await db_session.execute(stmt)).scalar_one_or_none()

    async def get_live(
        self, db_session: AsyncSession, *, organization_id: UUID, provider: str
    ) -> OrgProviderCredential | None:
        """The non-revoked credential (``active`` or ``invalid``), secret column deferred."""
        stmt = (
            select(OrgProviderCredential)
            .options(defer(OrgProviderCredential.encrypted_secret))
            .where(
                OrgProviderCredential.organization_id == organization_id,
                OrgProviderCredential.provider == provider,
                OrgProviderCredential.status != "revoked",
            )
        )
        return (await db_session.execute(stmt)).scalar_one_or_none()

    async def get_live_with_secret(
        self, db_session: AsyncSession, *, organization_id: UUID, provider: str
    ) -> OrgProviderCredential | None:
        """The non-revoked credential with its encrypted secret, for owner re-verification."""
        stmt = select(OrgProviderCredential).where(
            OrgProviderCredential.organization_id == organization_id,
            OrgProviderCredential.provider == provider,
            OrgProviderCredential.status != "revoked",
        )
        return (await db_session.execute(stmt)).scalar_one_or_none()

    async def list_for_org(
        self, db_session: AsyncSession, *, organization_id: UUID
    ) -> Sequence[OrgProviderCredential]:
        """Non-revoked credentials of the organization; never selects the secret."""
        stmt = (
            select(OrgProviderCredential)
            .options(defer(OrgProviderCredential.encrypted_secret))
            .where(
                OrgProviderCredential.organization_id == organization_id,
                OrgProviderCredential.status != "revoked",
            )
            .order_by(OrgProviderCredential.provider)
        )
        return (await db_session.execute(stmt)).scalars().all()

    async def create(
        self,
        db_session: AsyncSession,
        *,
        organization_id: UUID,
        provider: str,
        label: str,
        encrypted_secret: str,
        encryption_key_id: str,
        encryption_algorithm: str,
        secret_fingerprint: str,
        secret_last4: str,
        base_url: str | None,
        actor_user_id: UUID | None,
    ) -> OrgProviderCredential:
        row = OrgProviderCredential(
            organization_id=organization_id,
            provider=provider,
            label=label,
            encrypted_secret=encrypted_secret,
            encryption_key_id=encryption_key_id,
            encryption_algorithm=encryption_algorithm,
            secret_fingerprint=secret_fingerprint,
            secret_last4=secret_last4,
            base_url=base_url,
            status="active",
            version=1,
            created_by_id=actor_user_id,
            updated_by_id=actor_user_id,
        )
        db_session.add(row)
        await db_session.flush()
        return row

    async def rotate(
        self,
        db_session: AsyncSession,
        row: OrgProviderCredential,
        *,
        label: str,
        encrypted_secret: str,
        encryption_key_id: str,
        encryption_algorithm: str,
        secret_fingerprint: str,
        secret_last4: str,
        base_url: str | None,
        actor_user_id: UUID | None,
    ) -> OrgProviderCredential:
        """Replace the secret in place, bump ``version``, and reset verification state."""
        row.label = label
        row.encrypted_secret = encrypted_secret
        row.encryption_key_id = encryption_key_id
        row.encryption_algorithm = encryption_algorithm
        row.secret_fingerprint = secret_fingerprint
        row.secret_last4 = secret_last4
        row.base_url = base_url
        row.status = "active"
        row.last_verified_at = None
        row.last_error_code = None
        row.version = row.version + 1
        row.updated_by_id = actor_user_id
        await db_session.flush()
        return row

    async def mark_verified(
        self, db_session: AsyncSession, row: OrgProviderCredential, *, now: datetime | None = None
    ) -> None:
        row.status = "active"
        row.last_verified_at = now or datetime.now(UTC)
        row.last_error_code = None
        await db_session.flush()

    async def mark_invalid(
        self, db_session: AsyncSession, row: OrgProviderCredential, *, error_code: str
    ) -> None:
        row.status = "invalid"
        row.last_error_code = error_code
        await db_session.flush()

    async def revoke(
        self, db_session: AsyncSession, row: OrgProviderCredential, *, actor_user_id: UUID | None
    ) -> None:
        row.status = "revoked"
        row.updated_by_id = actor_user_id
        await db_session.flush()

    async def touch_last_used(
        self,
        db_session: AsyncSession,
        *,
        organization_id: UUID,
        credential_id: UUID,
        now: datetime | None = None,
    ) -> bool:
        """Set ``last_used_at`` at most once per hour; True when this call wrote it."""
        moment = now or datetime.now(UTC)
        stmt = (
            update(OrgProviderCredential)
            .where(
                OrgProviderCredential.id == credential_id,
                OrgProviderCredential.organization_id == organization_id,
                (OrgProviderCredential.last_used_at.is_(None))
                | (OrgProviderCredential.last_used_at < moment - LAST_USED_MIN_INTERVAL),
            )
            .values(last_used_at=moment)
        )
        result = await db_session.execute(stmt)
        return bool(getattr(result, "rowcount", 0))

    async def add_event(
        self,
        db_session: AsyncSession,
        *,
        row: OrgProviderCredential,
        event_type: str,
        actor_user_id: UUID | None,
        error_code: str | None = None,
    ) -> OrgProviderCredentialEvent:
        """Append a history entry. Carries the fingerprint and version, never the secret."""
        event = OrgProviderCredentialEvent(
            organization_id=row.organization_id,
            credential_id=row.id,
            provider=row.provider,
            event_type=event_type,
            actor_user_id=actor_user_id,
            version=row.version,
            secret_fingerprint=row.secret_fingerprint,
            error_code=error_code,
        )
        db_session.add(event)
        await db_session.flush()
        return event

    async def list_events(
        self,
        db_session: AsyncSession,
        *,
        organization_id: UUID,
        provider: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> Sequence[OrgProviderCredentialEvent]:
        stmt = select(OrgProviderCredentialEvent).where(
            OrgProviderCredentialEvent.organization_id == organization_id
        )
        if provider is not None:
            stmt = stmt.where(OrgProviderCredentialEvent.provider == provider)
        stmt = stmt.order_by(
            OrgProviderCredentialEvent.created_at.desc(), OrgProviderCredentialEvent.version.desc()
        ).limit(min(max(limit, 1), MAX_EVENTS_LIMIT))
        if offset > 0:
            stmt = stmt.offset(offset)
        return (await db_session.execute(stmt)).scalars().all()
