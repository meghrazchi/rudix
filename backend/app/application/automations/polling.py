"""The beat task: claim due automations, pick up lost runs, hand out waiting ones (AU-03)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.automations.executing import retry_time
from app.application.automations.planning import claim_due, hand_out_and_publish
from app.application.automations.saving import fail_or_retry
from app.core.config import settings
from app.core.logging import get_logger
from app.db import session as db_session
from app.db.tenant_context import tenant_context_scope
from app.domains.automations.errors import RunFailed
from app.domains.automations.repositories import automations, runs
from app.domains.automations.services.budget import lock_organization, settle

logger = get_logger("automations.polling")


async def reap(session: AsyncSession, *, organization_id: UUID, now: datetime) -> int:
    """Runs whose worker is gone: queue them again, or fail them after the last attempt.

    What the lost attempt spent is unknown, so its whole reservation counts as spent."""
    row = await lock_organization(session, organization_id=organization_id)
    lost = await runs.list_lost(session, organization_id=organization_id, now=now)
    for run in lost:
        automation = await automations.get(
            session, organization_id=organization_id, automation_id=run.automation_id, lock=True
        )
        assert automation is not None
        if run.cost_reserved_usd:
            settle(row, run, spent=run.cost_reserved_usd, now=now)
        run.lease_owner = run.lease_expires_at = None
        await fail_or_retry(
            session,
            run,
            automation,
            failure=RunFailed("worker_lost"),
            now=now,
            retry_at=retry_time,
        )
        await session.flush()
    await session.commit()
    return len(lost)


async def poll(
    *, now: datetime | None = None, session_factory: Callable[[], Any] | None = None
) -> dict[str, int]:
    """One bounded pass over all organizations. Two at once claim each time only once."""
    counts = {"due": 0, "claimed": 0, "lost": 0, "sent": 0, "errors": 0}
    if settings.automations_paused:
        return counts
    current = now or datetime.now(tz=UTC)
    factory = session_factory or db_session.SessionLocal
    limit = settings.automation_poll_batch
    async with (session_factory or db_session.maintenance_session)() as session:
        due = await automations.list_due(session, now=current, limit=limit)
        waiting = await automations.organizations_with_waiting_runs(
            session, now=current, limit=limit
        )
        # Ends the read, so it is not open while the organizations are worked on.
        await session.rollback()
    counts["due"] = len(due)

    async def attempt(organization_id: UUID, name: str, step: Callable[[Any], Any]) -> int:
        """One organization must not stop the others."""
        try:
            with tenant_context_scope(organization_id):
                async with factory() as session:
                    return int(await step(session))
        except Exception as exc:
            counts["errors"] += 1
            logger.warning(
                "automations.poll.failed",
                organization_id=str(organization_id),
                step=name,
                error_type=type(exc).__name__,
            )
            return 0

    def claim(organization_id: UUID, automation_id: UUID) -> Callable[[Any], Any]:
        async def step(session: Any) -> bool:
            outcome = await claim_due(
                session, organization_id=organization_id, automation_id=automation_id, now=current
            )
            return outcome == "claimed"

        return step

    def finish(organization_id: UUID, work: Callable[..., Any]) -> Callable[[Any], Any]:
        return lambda session: work(session, organization_id=organization_id, now=current)

    for organization_id, automation_id in due:
        counts["claimed"] += await attempt(
            organization_id, "claim", claim(organization_id, automation_id)
        )
    for organization_id in dict.fromkeys([*waiting, *(key[0] for key in due)]):
        counts["lost"] += await attempt(organization_id, "reap", finish(organization_id, reap))
        counts["sent"] += await attempt(
            organization_id, "hand_out", finish(organization_id, hand_out_and_publish)
        )
    logger.info("automations.polled", **counts)
    return counts
