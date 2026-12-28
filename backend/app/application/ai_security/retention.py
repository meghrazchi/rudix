"""Daily retention and partition upkeep of AI Protect (D29).

Each organization's own window applies by row deletes in short batches, the organization
that waited longest first, in rounds of a few batches each, so a large one cannot use up the
run. Events of organizations that no longer exist go too. Last, and one transaction each, the
monthly partitions are dropped that even the longest window has left behind: a drop needs a
short exclusive lock, and when it does not get it the deletes are done already.

Every step is idempotent: a rerun finds less or nothing to do.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.application.ai_security.emit import TASK_NAME
from app.application.ai_security.ingest import SessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import RETENTION_ERRORS_TOTAL, RETENTION_ROWS_TOTAL, count
from app.db.ai_activity_partitions import (
    drop_event_partition,
    ensure_event_partition,
    report_missing_event_partition,
)
from app.db.partitioning import add_months, month_start
from app.db.session import maintenance_session
from app.domains.ai_security.repositories.daily_stats import DailyStatsRepository
from app.domains.ai_security.repositories.retention import RetentionRepository

_logger = get_logger("events.ai_security")
_repository = RetentionRepository()
_stats = DailyStatsRepository()
_ORGANIZATION_PAGE = 500
_BATCHES_PER_TURN = 10
_MAX_DROPS = 60
_LOCK_ATTEMPTS = 3
_LOCK_RETRY_SECONDS = 5.0
_LOCK_NOT_AVAILABLE = "55P03"
_PERMISSION_DENIED = "42501"

_FOREVER = datetime(9999, 1, 1, tzinfo=UTC)

DeleteStep = Callable[[AsyncSession, int], Awaitable[int]]


class _Budget:
    """At most ``AI_SECURITY_RETENTION_MAX_BATCHES`` deletes per run; the next run goes on."""

    def __init__(self) -> None:
        self.left = settings.ai_security_retention_max_batches

    async def run(
        self, session_factory: SessionFactory, record: str, step: DeleteStep, turn: int
    ) -> tuple[int, bool]:
        """``(rows removed, nothing left)`` after at most ``turn`` batches."""
        size = settings.ai_security_retention_batch_size
        removed, finished = 0, False
        while turn > 0 and self.left > 0 and not finished:
            async with session_factory() as session, session.begin():
                deleted = await step(session, size)
            # An organization with nothing to delete costs no budget.
            self.left -= 1 if deleted else 0
            turn -= 1
            removed += deleted
            finished = deleted < size
        count(RETENTION_ROWS_TOTAL, removed, record=record)
        return removed, finished


async def _partition_step[T](
    session_factory: SessionFactory, step: str, work: Callable[[AsyncConnection], Awaitable[T]]
) -> T | None:
    """One partition change in its own transaction; a failure is counted, never raised."""
    attempt = 0
    while True:
        attempt += 1
        try:
            async with session_factory() as session, session.begin():
                return await work(await session.connection())
        except DBAPIError as exc:
            state = getattr(exc.orig, "sqlstate", None)
            if state == _LOCK_NOT_AVAILABLE and attempt < _LOCK_ATTEMPTS:
                await asyncio.sleep(_LOCK_RETRY_SECONDS)
                continue
            count(RETENTION_ERRORS_TOTAL, step=step)
            _logger.error(
                "ai_security.partition_step_failed",
                step=step,
                attempts=attempt,
                error_type=type(exc.orig).__name__,
                hint="The database role may not change partitions: set DATABASE_MAINTENANCE_URL "
                "to the rudix_maintenance role (deploy/sql/provision_roles.sql)."
                if state == _PERMISSION_DENIED
                else None,
            )
            return None


async def ensure_partitions(
    now: datetime | None = None, *, session_factory: SessionFactory = maintenance_session
) -> list[str]:
    """Create this month's and the next partitions; return the new months."""
    current = now or datetime.now(UTC)
    created: list[str] = []
    for offset in range(settings.ai_security_partition_months_ahead + 1):
        month = add_months(month_start(current), offset)

        async def ensure(conn: AsyncConnection, month: date = month) -> bool:
            return await ensure_event_partition(conn, month)

        if await _partition_step(session_factory, "ensure_partition", ensure):
            created.append(month.isoformat())
    async with session_factory() as session, session.begin():
        await report_missing_event_partition(await session.connection(), now=current)
    return created


async def _drop_partitions(session_factory: SessionFactory, cutoff: datetime) -> int:
    async def drop(conn: AsyncConnection) -> str | None:
        return await drop_event_partition(conn, cutoff=cutoff)

    dropped = 0
    while dropped < _MAX_DROPS and (
        await _partition_step(session_factory, "drop_partition", drop) is not None
    ):
        dropped += 1
    return dropped


async def _purge_organizations(
    budget: _Budget, session_factory: SessionFactory, current: datetime
) -> dict[str, int]:
    """Every organization gets its turn before one of them gets a second."""
    removed = {"event": 0, "issue": 0, "finding": 0, "daily_stat": 0}
    unfinished: list[tuple[UUID, datetime, datetime]] = []
    while budget.left > 0:
        async with session_factory() as session, session.begin():
            page = await _repository.next_organizations(
                session, run_started=current, limit=_ORGANIZATION_PAGE
            )
        turns = [
            (
                organization_id,
                current - timedelta(days=event_days or settings.ai_security_event_retention_days),
                current - timedelta(days=issue_days or settings.ai_security_issue_retention_days),
            )
            for organization_id, event_days, issue_days in page
        ]
        if not turns:
            turns, unfinished = unfinished, []
        if not turns:
            break
        for turn in turns:
            if budget.left <= 0:
                break
            if not await _purge_turn(budget, session_factory, turn, current, removed):
                unfinished.append(turn)
    return removed


async def _purge_turn(
    budget: _Budget,
    session_factory: SessionFactory,
    turn: tuple[UUID, datetime, datetime],
    current: datetime,
    removed: dict[str, int],
) -> bool:
    organization_id, event_cutoff, issue_cutoff = turn
    finished = True
    for record, step in (
        (
            "event",
            lambda session, size: _repository.delete_events(
                session, organization_id=organization_id, cutoff=event_cutoff, limit=size
            ),
        ),
        (
            "issue",
            lambda session, size: _repository.delete_issues(
                session, organization_id=organization_id, cutoff=issue_cutoff, limit=size
            ),
        ),
        (
            # D29: kept as long as issues, counted from the last scan that still found it.
            "finding",
            lambda session, size: _repository.delete_findings(
                session, organization_id=organization_id, cutoff=issue_cutoff, limit=size
            ),
        ),
        (
            "daily_stat",
            lambda session, size: _stats.purge(
                session, organization_id=organization_id, before=issue_cutoff.date(), limit=size
            ),
        ),
    ):
        rows, done = await budget.run(session_factory, record, step, _BATCHES_PER_TURN)
        removed[record] += rows
        finished = finished and done
    async with session_factory() as session, session.begin():
        await _repository.mark_purged(session, organization_id=organization_id, at=current)
    return finished


async def delete_organization_events(
    organization_id: UUID, *, session_factory: SessionFactory = maintenance_session
) -> int:
    """All events of one organization. Call it when an organization is deleted; the daily
    run does the same for organizations that are gone already."""
    budget = _Budget()
    removed, _ = await budget.run(
        session_factory,
        "event",
        lambda session, size: _repository.delete_events(
            session,
            organization_id=organization_id,
            cutoff=_FOREVER,
            limit=size,
        ),
        budget.left,
    )
    return removed


async def _purge_orphans(budget: _Budget, session_factory: SessionFactory) -> int:
    removed = 0
    after: UUID | None = None
    while budget.left > 0:
        async with session_factory() as session, session.begin():
            owner = await _repository.next_event_owner(session, after=after)
        if owner is None:
            break
        after, exists = owner
        if not exists:
            deleted = await delete_organization_events(after, session_factory=session_factory)
            budget.left -= 1
            removed += deleted
    return removed


async def purge_expired(
    now: datetime | None = None, *, session_factory: SessionFactory = maintenance_session
) -> dict[str, Any]:
    current = now or datetime.now(UTC)
    default_days = settings.ai_security_event_retention_days
    budget = _Budget()
    removed = await _purge_organizations(budget, session_factory, current)
    orphans = await _purge_orphans(budget, session_factory)
    rejected, _ = await budget.run(
        session_factory,
        "rejected_payload",
        lambda session, size: _repository.delete_rejected_payloads(
            session,
            task_name=TASK_NAME,
            cutoff=current - timedelta(days=default_days),
            limit=size,
        ),
        budget.left,
    )
    async with session_factory() as session, session.begin():
        longest = await _repository.longest_event_window(session, default=default_days)
    result = {
        "events": removed["event"] + orphans,
        "issues": removed["issue"],
        "findings": removed["finding"],
        "daily_stats": removed["daily_stat"],
        "rejected_payloads": rejected,
        "complete": budget.left > 0,
        "partitions_dropped": await _drop_partitions(
            session_factory, current - timedelta(days=longest)
        ),
    }
    _logger.info("ai_security.retention_completed", **result)
    return result
