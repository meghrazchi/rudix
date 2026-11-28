from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache_invalidation import mark_dirty
from app.models.auth_session import AuthRefreshSession


def _mark_revoked_owners(session: AsyncSession, owner_ids: list[UUID]) -> int:
    """Record revoked sessions' owners for post-commit cache invalidation (R04-05)."""
    mark_dirty(session, user_ids=owner_ids)
    return len(owner_ids)


class AuthSessionRepository:
    async def create_session(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID,
        session_id: UUID,
        refresh_token_hash: str,
        refresh_token_jti: str,
        device_name: str | None,
        user_agent: str | None,
        ip_address: str | None,
        expires_at: datetime,
        auth_method: str = "password",
        mfa_verified_at: datetime | None = None,
        sso_organization_id: UUID | None = None,
    ) -> AuthRefreshSession:
        record = AuthRefreshSession(
            organization_id=organization_id,
            user_id=user_id,
            session_id=session_id,
            refresh_token_hash=refresh_token_hash,
            refresh_token_jti=refresh_token_jti,
            device_name=device_name,
            user_agent=user_agent,
            ip_address=ip_address,
            expires_at=expires_at,
            auth_method=auth_method,
            mfa_verified_at=mfa_verified_at,
            sso_organization_id=sso_organization_id,
        )
        session.add(record)
        await session.flush()
        return record

    async def get_session_by_token_hash(
        self,
        session: AsyncSession,
        *,
        refresh_token_hash: str,
    ) -> AuthRefreshSession | None:
        result = await session.execute(
            select(AuthRefreshSession).where(
                AuthRefreshSession.refresh_token_hash == refresh_token_hash
            )
        )
        return result.scalar_one_or_none()

    async def get_active_session_by_id(
        self,
        session: AsyncSession,
        *,
        session_id: UUID,
    ) -> AuthRefreshSession | None:
        result = await session.execute(
            select(AuthRefreshSession)
            .where(AuthRefreshSession.session_id == session_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .where(AuthRefreshSession.expires_at > func.now())
            .order_by(AuthRefreshSession.created_at.desc())
        )
        return result.scalars().first()

    async def get_session_by_id(
        self,
        session: AsyncSession,
        *,
        session_id: UUID,
    ) -> AuthRefreshSession | None:
        result = await session.execute(
            select(AuthRefreshSession)
            .where(AuthRefreshSession.session_id == session_id)
            .order_by(AuthRefreshSession.created_at.desc())
        )
        return result.scalars().first()

    async def list_active_sessions_for_user(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        limit: int = 20,
        offset: int = 0,
    ) -> list[AuthRefreshSession]:
        result = await session.execute(
            select(AuthRefreshSession)
            .where(AuthRefreshSession.user_id == user_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .where(AuthRefreshSession.expires_at > func.now())
            .order_by(AuthRefreshSession.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        return list(result.scalars().all())

    async def count_active_sessions_for_user(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
    ) -> int:
        result = await session.execute(
            select(func.count(AuthRefreshSession.id)).where(
                AuthRefreshSession.user_id == user_id,
                AuthRefreshSession.revoked_at.is_(None),
                AuthRefreshSession.expires_at > func.now(),
            )
        )
        return int(result.scalar_one())

    async def mark_session_revoked(
        self,
        session: AsyncSession,
        *,
        session_id: UUID,
        revoked_at: datetime,
        reason: str,
    ) -> int:
        result = await session.execute(
            update(AuthRefreshSession)
            .where(AuthRefreshSession.session_id == session_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=reason)
            .returning(AuthRefreshSession.user_id)
        )
        return _mark_revoked_owners(session, list(result.scalars()))

    async def mark_user_sessions_revoked(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        revoked_at: datetime,
        reason: str,
    ) -> int:
        result = await session.execute(
            update(AuthRefreshSession)
            .where(AuthRefreshSession.user_id == user_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=reason)
        )
        # R04-05: cached principal snapshots for this user are dropped on commit.
        mark_dirty(session, user_ids=[user_id])
        return int(getattr(result, "rowcount", 0) or 0)

    async def mark_token_revoked(
        self,
        session: AsyncSession,
        *,
        refresh_token_hash: str,
        revoked_at: datetime,
        reason: str,
    ) -> int:
        result = await session.execute(
            update(AuthRefreshSession)
            .where(AuthRefreshSession.refresh_token_hash == refresh_token_hash)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=reason)
            .returning(AuthRefreshSession.user_id)
        )
        return _mark_revoked_owners(session, list(result.scalars()))

    # 0.9.0 (R09-02): MFA marks, revocation that keeps the caller's session, owned lookups.
    async def mark_session_mfa_verified(
        self,
        session: AsyncSession,
        *,
        session_id: UUID,
        verified_at: datetime,
    ) -> int:
        result = await session.execute(
            update(AuthRefreshSession)
            .where(AuthRefreshSession.session_id == session_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .values(mfa_verified_at=verified_at)
            .returning(AuthRefreshSession.user_id)
        )
        # The principal snapshot caches mfa_verified_at: drop it on commit.
        return _mark_revoked_owners(session, list(result.scalars()))

    async def mark_user_sessions_revoked_except(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        keep_session_id: UUID | None,
        revoked_at: datetime,
        reason: str,
    ) -> int:
        """Revoke every active session of the user except ``keep_session_id``."""
        statement = (
            update(AuthRefreshSession)
            .where(AuthRefreshSession.user_id == user_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .values(revoked_at=revoked_at, revoked_reason=reason)
            .returning(AuthRefreshSession.session_id)
        )
        if keep_session_id is not None:
            statement = statement.where(AuthRefreshSession.session_id != keep_session_id)
        result = await session.execute(statement)
        revoked = {row for row in result.scalars()}
        mark_dirty(session, user_ids=[user_id])
        return len(revoked)

    async def get_active_session_for_user(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        session_id: UUID,
    ) -> AuthRefreshSession | None:
        result = await session.execute(
            select(AuthRefreshSession)
            .where(AuthRefreshSession.user_id == user_id)
            .where(AuthRefreshSession.session_id == session_id)
            .where(AuthRefreshSession.revoked_at.is_(None))
            .where(AuthRefreshSession.expires_at > func.now())
            .order_by(AuthRefreshSession.created_at.desc())
        )
        return result.scalars().first()

    async def update_last_used(
        self,
        session: AsyncSession,
        *,
        refresh_token_hash: str,
        last_used_at: datetime,
    ) -> int:
        result = await session.execute(
            update(AuthRefreshSession)
            .where(AuthRefreshSession.refresh_token_hash == refresh_token_hash)
            .values(last_used_at=last_used_at)
        )
        return int(getattr(result, "rowcount", 0) or 0)
