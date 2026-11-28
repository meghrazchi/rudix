"""Persistence for MFA factors, recovery codes, and organisation login policies (R09-02).

Secrets reach this layer only encrypted and recovery codes only as keyed hashes. The two
single-use writes (a TOTP step, a recovery code) are conditional ``UPDATE`` statements, so
concurrent requests with the same code succeed at most once.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mfa import UserMfaFactor, UserMfaRecoveryCode
from app.models.org_login_policy import OrgLoginPolicy


def _rowcount(result: object) -> int:
    return int(getattr(result, "rowcount", 0) or 0)


class MfaRepository:
    async def get_factor(
        self, session: AsyncSession, *, user_id: UUID, status: str
    ) -> UserMfaFactor | None:
        result = await session.execute(
            select(UserMfaFactor)
            .where(
                UserMfaFactor.user_id == user_id,
                UserMfaFactor.factor_type == "totp",
                UserMfaFactor.status == status,
            )
            .order_by(UserMfaFactor.created_at.desc())
            .execution_options(populate_existing=True)
        )
        return result.scalars().first()

    async def has_active_factor(self, session: AsyncSession, *, user_id: UUID) -> bool:
        result = await session.execute(
            select(UserMfaFactor.id)
            .where(UserMfaFactor.user_id == user_id, UserMfaFactor.status == "active")
            .limit(1)
        )
        return result.scalar_one_or_none() is not None

    async def add_pending_factor(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        encrypted_secret: str,
        key_id: str,
        algorithm: str,
    ) -> UserMfaFactor:
        """Store a pending factor, replacing any older pending one of the user."""
        await session.execute(
            delete(UserMfaFactor)
            .where(UserMfaFactor.user_id == user_id, UserMfaFactor.status == "pending")
            .execution_options(synchronize_session=False)
        )
        factor = UserMfaFactor(
            user_id=user_id,
            factor_type="totp",
            status="pending",
            encrypted_secret=encrypted_secret,
            secret_key_id=key_id,
            secret_algorithm=algorithm,
        )
        session.add(factor)
        await session.flush()
        return factor

    async def advance_step(
        self, session: AsyncSession, *, factor_id: UUID, step: int, used_at: datetime
    ) -> bool:
        """Record ``step`` as used when it is newer than the stored one (replay-safe)."""
        result = await session.execute(
            update(UserMfaFactor)
            .where(
                UserMfaFactor.id == factor_id,
                or_(UserMfaFactor.last_used_step.is_(None), UserMfaFactor.last_used_step < step),
            )
            .values(last_used_step=step, last_used_at=used_at)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result) == 1

    async def activate(
        self, session: AsyncSession, *, factor_id: UUID, user_id: UUID, confirmed_at: datetime
    ) -> None:
        # One active factor per type: an older active one (re-enrolment) is replaced.
        await session.execute(
            delete(UserMfaFactor)
            .where(
                UserMfaFactor.user_id == user_id,
                UserMfaFactor.status == "active",
                UserMfaFactor.id != factor_id,
            )
            .execution_options(synchronize_session=False)
        )
        await session.execute(
            update(UserMfaFactor)
            .where(UserMfaFactor.id == factor_id)
            .values(status="active", confirmed_at=confirmed_at)
            .execution_options(synchronize_session=False)
        )

    async def delete_factors(self, session: AsyncSession, *, user_id: UUID) -> int:
        """Delete every factor of the user; recovery codes cascade with them."""
        await session.execute(
            delete(UserMfaRecoveryCode)
            .where(UserMfaRecoveryCode.user_id == user_id)
            .execution_options(synchronize_session=False)
        )
        result = await session.execute(
            delete(UserMfaFactor)
            .where(UserMfaFactor.user_id == user_id)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result)

    async def replace_recovery_codes(
        self,
        session: AsyncSession,
        *,
        user_id: UUID,
        factor_id: UUID,
        code_hashes: Sequence[str],
    ) -> None:
        await session.execute(
            delete(UserMfaRecoveryCode)
            .where(UserMfaRecoveryCode.user_id == user_id)
            .execution_options(synchronize_session=False)
        )
        session.add_all(
            [
                UserMfaRecoveryCode(user_id=user_id, factor_id=factor_id, code_hash=code_hash)
                for code_hash in code_hashes
            ]
        )
        await session.flush()

    async def use_recovery_code(
        self, session: AsyncSession, *, user_id: UUID, code_hash: str, used_at: datetime
    ) -> bool:
        result = await session.execute(
            update(UserMfaRecoveryCode)
            .where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.code_hash == code_hash,
                UserMfaRecoveryCode.used_at.is_(None),
            )
            .values(used_at=used_at)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result) == 1

    async def count_unused_codes(self, session: AsyncSession, *, user_id: UUID) -> int:
        result = await session.execute(
            select(func.count(UserMfaRecoveryCode.id)).where(
                UserMfaRecoveryCode.user_id == user_id,
                UserMfaRecoveryCode.used_at.is_(None),
            )
        )
        return int(result.scalar_one())


class OrgLoginPolicyRepository:
    async def get(self, session: AsyncSession, *, organization_id: UUID) -> OrgLoginPolicy | None:
        result = await session.execute(
            select(OrgLoginPolicy).where(OrgLoginPolicy.organization_id == organization_id)
        )
        return result.scalar_one_or_none()

    async def list_for_organizations(
        self, session: AsyncSession, *, organization_ids: Sequence[UUID]
    ) -> list[OrgLoginPolicy]:
        if not organization_ids:
            return []
        # The caller's own memberships: read across organisations on purpose.
        result = await session.execute(
            select(OrgLoginPolicy)
            .where(OrgLoginPolicy.organization_id.in_(organization_ids))
            .execution_options(bypass_tenant_guard=True)
        )
        return list(result.scalars().all())

    async def get_or_create(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> OrgLoginPolicy:
        policy = await self.get(session, organization_id=organization_id)
        if policy is None:
            policy = OrgLoginPolicy(organization_id=organization_id)
            session.add(policy)
            await session.flush()
        return policy
