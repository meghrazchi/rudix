"""Is AI monitoring on for this organization? (flag ``ai_security_monitoring``, F159)

The answer is remembered per process for ``AI_SECURITY_FLAG_MEMO_SECONDS``, so with the flag
off an action pays one dictionary lookup. The chat pipeline already loads the
organization's flag overrides and passes the answer in, at no cost at all.
"""

from __future__ import annotations

from collections import OrderedDict
from time import monotonic
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.feature_flag_service import FeatureFlagService

FLAG_NAME = "ai_security_monitoring"
_MAX_ORGANIZATIONS = 10_000

_memo: OrderedDict[UUID, tuple[float, bool]] = OrderedDict()
_flags = FeatureFlagService()


def remembered(organization_id: UUID) -> bool | None:
    """The answer when it is known and fresh, else ``None``."""
    entry = _memo.get(organization_id)
    if entry is None or entry[0] <= monotonic():
        return None
    return entry[1]


def remember(organization_id: UUID, enabled: bool) -> None:
    _memo[organization_id] = (monotonic() + settings.ai_security_flag_memo_seconds, enabled)
    _memo.move_to_end(organization_id)
    while len(_memo) > _MAX_ORGANIZATIONS:
        _memo.popitem(last=False)


def any_enabled() -> bool:
    """True when this process knows of an organization with monitoring on, or it is the default."""
    return settings.feature_enable_ai_security_monitoring or any(on for _, on in _memo.values())


def forget_all() -> None:
    _memo.clear()


async def monitoring_enabled(session: AsyncSession, organization_id: UUID) -> bool:
    """Resolve the flag; the lookup runs in a SAVEPOINT so a failure cannot spoil the caller's
    transaction (it raises, and the emitter treats that as a failed emit)."""
    known = remembered(organization_id)
    if known is not None:
        return known
    async with session.begin_nested():
        enabled = await _flags.is_enabled(
            session, organization_id=organization_id, flag_name=FLAG_NAME
        )
    remember(organization_id, enabled)
    return enabled
