"""How far an old chat link shows its session once the outbound guard is on (R19-07).

A link made under the guard stores the time of the last message that was checked. A link from
before has none and would go on showing every new message unchecked. It is frozen the first
time it is opened under the guard: at the last change of the organization's switch, or at that
moment when the switch is the installation's default, because then no reliable time is stored.
"""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security import gate
from app.application.ai_security.emit import report_failure
from app.domains.admin.repositories.feature_flags import FeatureFlagRepository
from app.models.chat_share import ChatShare

_flags = FeatureFlagRepository()


async def shown_until(session: AsyncSession, share: ChatShare) -> datetime | None:
    """The time of the last message the link shows; ``None``: all of them. The caller
    commits."""
    if share.content_until is not None:
        return share.content_until
    try:
        if not await gate.inline_guard.enabled(session, share.organization_id):
            return None
    except Exception as exc:
        # Nobody knows whether the guard is on: only what the link was made for.
        report_failure("guard", share.organization_id, exc)
        return share.created_at
    until = datetime.now(UTC)
    switch = await _flags.get(
        session, organization_id=share.organization_id, flag_name=gate.INLINE_GUARD_FLAG
    )
    if switch is not None and switch.enabled:
        since = switch.overridden_at
        until = min(until, since if since.tzinfo else since.replace(tzinfo=UTC))
    await session.execute(
        update(ChatShare)
        .where(ChatShare.id == share.id, ChatShare.content_until.is_(None))
        .values(content_until=until)
        .execution_options(synchronize_session=False)
    )
    # Of two first views the earlier one decides.
    return await session.scalar(select(ChatShare.content_until).where(ChatShare.id == share.id))
