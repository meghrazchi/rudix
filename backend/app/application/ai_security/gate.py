"""Are the AI Protect features on for this organization? (F159 flags)

One gate per flag: ``ai_security_monitoring`` (the module functions), ``data_scan``
(``data_scan_policies_v2``) and ``inline_guard`` (``ai_security_inline_guard``).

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
DATA_SCAN_FLAG = "data_scan_policies_v2"
INLINE_GUARD_FLAG = "ai_security_inline_guard"
_MAX_ORGANIZATIONS = 10_000

_flags = FeatureFlagService()


class FlagGate:
    def __init__(self, flag_name: str) -> None:
        self.flag_name = flag_name
        self._setting = f"feature_enable_{flag_name}"
        self._memo: OrderedDict[UUID, tuple[float, bool]] = OrderedDict()

    def remembered(self, organization_id: UUID) -> bool | None:
        """The answer when it is known and fresh, else ``None``."""
        entry = self._memo.get(organization_id)
        if entry is None or entry[0] <= monotonic():
            return None
        return entry[1]

    def remember(self, organization_id: UUID, enabled: bool) -> None:
        self._memo[organization_id] = (
            monotonic() + settings.ai_security_flag_memo_seconds,
            enabled,
        )
        self._memo.move_to_end(organization_id)
        while len(self._memo) > _MAX_ORGANIZATIONS:
            self._memo.popitem(last=False)

    def any_enabled(self) -> bool:
        """True when this process knows of an organization with it on, or it is the default."""
        return bool(getattr(settings, self._setting)) or any(on for _, on in self._memo.values())

    def forget_all(self) -> None:
        self._memo.clear()

    async def enabled(self, session: AsyncSession, organization_id: UUID) -> bool:
        """Resolve the flag; the lookup runs in a SAVEPOINT so a failure cannot spoil the
        caller's transaction (it raises, and the caller decides what that means)."""
        known = self.remembered(organization_id)
        if known is not None:
            return known
        async with session.begin_nested():
            answer = await _flags.is_enabled(
                session, organization_id=organization_id, flag_name=self.flag_name
            )
        self.remember(organization_id, answer)
        return answer


monitoring = FlagGate(FLAG_NAME)
data_scan = FlagGate(DATA_SCAN_FLAG)
inline_guard = FlagGate(INLINE_GUARD_FLAG)

remembered = monitoring.remembered
remember = monitoring.remember
any_enabled = monitoring.any_enabled
monitoring_enabled = monitoring.enabled


def forget_all() -> None:
    for gate in (monitoring, data_scan, inline_guard):
        gate.forget_all()
