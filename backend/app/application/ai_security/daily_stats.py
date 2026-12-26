"""Keeps ``ai_security_daily_stats`` right (R19-08).

The engine adds to the counts in the transaction that opens an issue or finds a topic. Two
periodic tasks complete them:

- ``mark_quiet_organizations`` (hourly) notes that an organization without waiting activity was
  watched, so a day on which nothing happened shows zero and a day on which the engine did not
  run shows no data. A busy organization is marked by the engine itself.
- ``recount`` (nightly) counts the last days again from the issues and events and replaces what
  differs. It holds the organization's engine lock and leaves out events whose topics are not
  found yet, so it and the engine never count the same thing twice.

Both can be repeated or killed at any point without changing a result.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.emit import PARKED_FROM, TASK_NAME
from app.application.ai_security.gate import DATA_SCAN_FLAG, FLAG_NAME
from app.application.ai_security.ingest import SessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import (
    STATS_CORRECTED_TOTAL,
    STATS_RECOUNT_ORGANIZATIONS_TOTAL,
    count,
)
from app.db.session import maintenance_session
from app.domains.ai_security.repositories.activity import ActivityRepository
from app.domains.ai_security.repositories.daily_stats import DailyStatsRepository, utc_day
from app.models.ai_security_stats import StatMetric

_ORGANIZATION_PAGE = 500
_logger = get_logger("events.ai_security")
_activity = ActivityRepository()
_stats = DailyStatsRepository()


async def _page(session_factory: SessionFactory, after: UUID | None) -> list[UUID]:
    async with session_factory() as session:
        return await _stats.organizations(session, after=after, limit=_ORGANIZATION_PAGE)


async def _mark_page(session: AsyncSession, page: list[UUID], day: date) -> int:
    """Mark the quiet organizations of a page; the topic step counts only with monitoring on."""
    watched = page
    marked = 0
    for metric, flag in (
        (StatMetric.engine_active, FLAG_NAME),
        (StatMetric.topics_active, DATA_SCAN_FLAG),
    ):
        watched = await _stats.quiet(
            session,
            organization_ids=watched,
            flag_name=flag,
            default=bool(getattr(settings, f"feature_enable_{flag}")),
            task_name=TASK_NAME,
            parked_from=PARKED_FROM,
            topics=metric is StatMetric.topics_active,
        )
        await _stats.mark(session, organization_ids=watched, metric=metric, days=[day])
        marked = max(marked, len(watched))
    return marked


async def mark_quiet_organizations(
    now: datetime | None = None, *, session_factory: SessionFactory = maintenance_session
) -> int:
    day = utc_day(now or datetime.now(UTC))
    marked = 0
    after: UUID | None = None
    while page := await _page(session_factory, after):
        after = page[-1]
        async with session_factory() as session, session.begin():
            marked += await _mark_page(session, page, day)
    return marked


async def recount_day(
    organization_id: UUID, day: date, *, session_factory: SessionFactory = maintenance_session
) -> int | None:
    """Replace one day's counts; return how many rows changed, ``None`` when the engine is busy."""
    async with session_factory() as session, session.begin():
        state = await _activity.lock_state(session, organization_id=organization_id)
        if state is None:
            return None
        counts = await _stats.issues_of_day(session, organization_id=organization_id, day=day)
        counts += await _stats.topics_of_day(
            session, organization_id=organization_id, day=day, up_to=state.topics_sequence
        )
        return await _stats.replace_day(
            session, organization_id=organization_id, day=day, counts=counts
        )


async def _recount_organization(
    session_factory: SessionFactory, organization_id: UUID, today: date
) -> tuple[str, int]:
    """One transaction per day, so the engine waits for a single day at most."""
    corrected = 0
    outcome = "counted"
    for back in range(settings.ai_security_stats_recount_days + 1):
        try:
            changed = await recount_day(
                organization_id, today - timedelta(days=back), session_factory=session_factory
            )
        except Exception as exc:
            _logger.error(
                "ai_security.stats_recount_failed",
                organization_id=str(organization_id),
                days_back=back,
                error_type=type(exc).__name__,
            )
            return "failed", corrected
        if changed is None:  # the next run covers the same days
            outcome = "busy"
        else:
            corrected += changed
    return outcome, corrected


async def recount(
    now: datetime | None = None, *, session_factory: SessionFactory = maintenance_session
) -> dict[str, int]:
    today = utc_day(now or datetime.now(UTC))
    result = {"counted": 0, "busy": 0, "failed": 0, "corrected": 0}
    after: UUID | None = None
    while page := await _page(session_factory, after):
        after = page[-1]
        for organization_id in page:
            outcome, corrected = await _recount_organization(
                session_factory, organization_id, today
            )
            count(STATS_RECOUNT_ORGANIZATIONS_TOTAL, outcome=outcome)
            count(STATS_CORRECTED_TOTAL, corrected)
            result[outcome] += 1
            result["corrected"] += corrected
    _logger.info("ai_security.stats_recounted", **result)
    return result
