"""Organisation login policy: cached per-organisation reads and MFA enforcement state (R09-02).

No ``org_login_policies`` row means today's behaviour (MFA not required). The snapshot is
cached under the organisation scope (namespace ``org_login_policy``); a policy write bumps
the organisation version on commit (``cache_invalidation``), so the next request reloads it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import NAMESPACE_ORG_LOGIN_POLICY, OrgScope, get_or_load
from app.core.config import settings
from app.domains.auth.repositories.mfa import OrgLoginPolicyRepository
from app.models.org_login_policy import OrgLoginPolicy

DEFAULT_GRACE_PERIOD_DAYS = 7

_repository = OrgLoginPolicyRepository()


class MfaEnforcement(StrEnum):
    # MFA is not required by the organisation.
    none = "none"
    # Required, but members without a factor may still sign in until ``due_at``.
    grace = "grace"
    # Required and the grace period has ended: members without a factor are blocked.
    enforced = "enforced"


class LoginPolicySnapshot(BaseModel):
    organization_id: UUID
    mfa_required: bool = False
    mfa_grace_period_days: int = DEFAULT_GRACE_PERIOD_DAYS
    mfa_required_since: datetime | None = None

    def enrolment_due_at(self) -> datetime | None:
        if not self.mfa_required or self.mfa_required_since is None:
            return None
        return _aware(self.mfa_required_since) + timedelta(days=self.mfa_grace_period_days)

    def enforcement(self, now: datetime) -> MfaEnforcement:
        if not self.mfa_required:
            return MfaEnforcement.none
        due_at = self.enrolment_due_at()
        if due_at is not None and now < due_at:
            return MfaEnforcement.grace
        return MfaEnforcement.enforced


_ADAPTER: TypeAdapter[LoginPolicySnapshot] = TypeAdapter(LoginPolicySnapshot)


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def snapshot_from_row(organization_id: UUID, row: OrgLoginPolicy | None) -> LoginPolicySnapshot:
    if row is None:
        return LoginPolicySnapshot(organization_id=organization_id)
    return LoginPolicySnapshot(
        organization_id=organization_id,
        mfa_required=bool(row.mfa_required),
        mfa_grace_period_days=int(row.mfa_grace_period_days),
        mfa_required_since=row.mfa_required_since,
    )


async def load_policy(session: AsyncSession, organization_id: UUID) -> LoginPolicySnapshot:
    """The organisation's policy from the cache, or the database on a miss."""

    async def loader() -> LoginPolicySnapshot:
        row = await _repository.get(session, organization_id=organization_id)
        return snapshot_from_row(organization_id, row)

    return await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_ORG_LOGIN_POLICY,
        key_id="policy",
        ttl=settings.cache_ttl_auth_session_seconds,
        adapter=_ADAPTER,
        loader=loader,
    )


async def load_policies(
    session: AsyncSession, organization_ids: list[UUID]
) -> list[LoginPolicySnapshot]:
    """Uncached read of several organisations' policies (MFA disable checks every org)."""
    rows = await _repository.list_for_organizations(session, organization_ids=organization_ids)
    by_org = {row.organization_id: row for row in rows}
    return [snapshot_from_row(org_id, by_org.get(org_id)) for org_id in organization_ids]
