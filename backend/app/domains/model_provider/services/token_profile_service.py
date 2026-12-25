"""The organization's token profile, read once per unit of work (``app.core.token_profile``).

Cached under the organization scope; any write to its model provider settings row bumps the
organization's cache version on commit (``app.core.cache_invalidation``).
"""

from __future__ import annotations

from typing import Any, cast
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import OrgScope, get_or_load
from app.core.config import settings
from app.models.model_provider_settings import OrgModelProviderSettings

NAMESPACE_TOKEN_PROFILE = "token_profile"
_ADAPTER: TypeAdapter[str | None] = TypeAdapter(cast(Any, str | None))


async def organization_token_profile(db: AsyncSession, organization_id: UUID) -> str | None:
    """The profile the organization chose; ``None`` inherits ``TOKEN_PROFILE``."""

    async def load() -> str | None:
        found: str | None = await db.scalar(
            select(OrgModelProviderSettings.token_profile).where(
                OrgModelProviderSettings.organization_id == organization_id
            )
        )
        return found

    return await get_or_load(
        scope=OrgScope(organization_id),
        namespace=NAMESPACE_TOKEN_PROFILE,
        key_id="organization",
        ttl=settings.cache_ttl_profiles_seconds,
        adapter=_ADAPTER,
        loader=load,
    )
