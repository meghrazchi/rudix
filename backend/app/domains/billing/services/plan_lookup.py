"""The organisation's current plan key, cached per organisation (for B2 and the UI).

``manual`` when payments are off (``BILLING_PROVIDER=none``) or the organisation has no live
subscription; plans are then assigned by hand through the quota policy. Cached under the
organisation scope (namespace ``billing_plan``); subscription writes mark the organisation
dirty, so the value changes on commit.
"""

from __future__ import annotations

from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import OrgScope, get_or_load
from app.core.config import settings
from app.domains.billing.providers.factory import payments_enabled
from app.domains.billing.repositories.billing import (
    LIVE_SUBSCRIPTION_STATUSES,
    BillingRepository,
)

MANUAL_PLAN_KEY = "manual"
NAMESPACE_BILLING_PLAN = "billing_plan"
_ADAPTER: TypeAdapter[str] = TypeAdapter(str)
_repo = BillingRepository()


async def _load(session: AsyncSession, organization_id: UUID) -> str:
    row = await _repo.current_subscription(session, organization_id)
    if row is None or row.status not in LIVE_SUBSCRIPTION_STATUSES:
        return MANUAL_PLAN_KEY
    return row.plan_key


async def current_plan_key(session: AsyncSession, *, organization_id: UUID) -> str:
    if not payments_enabled():
        return MANUAL_PLAN_KEY

    async def loader() -> str:
        return await _load(session, organization_id)

    return await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_BILLING_PLAN,
        key_id="plan_key",
        ttl=settings.cache_ttl_policies_seconds,
        adapter=_ADAPTER,
        loader=loader,
    )
