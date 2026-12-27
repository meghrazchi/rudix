"""Run leases, heartbeats, concurrency caps, and the stale-run sweep (R06-11).

A lease is a conditional ``UPDATE``: the run is ``queued``, or ``running`` with no owner
(released after a long ``Retry-After`` or by the reaper), the same owner (a Celery retry or
redelivery of the same message), or a heartbeat older than
``CONNECTOR_SYNC_STALE_SECONDS``. Every page commit is conditional on the owner, so a
worker that lost its lease stops instead of writing next to the new owner.

``resume_count`` counts takeovers from a worker that never gave the run back. It returns to 0
with every committed page, so only a run that breaks its worker at the same place reaches
``CONNECTOR_SYNC_MAX_RESUMES``.
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import DateTime, and_, case, func, literal, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.portability.services.org_lifecycle import organization_is_active_clause
from app.models.connector_sync import ConnectorSyncRun
from app.models.enums import ConnectorSyncRunStatus

QUEUED = ConnectorSyncRunStatus.queued.value
RUNNING = ConnectorSyncRunStatus.running.value
# How often the wait before a queued run is sent again may double.
_RESEND_DOUBLINGS = 4
# A message with a countdown may come this late before the sweep sends another one.
_RESUME_GRACE = timedelta(seconds=120)


class LeaseLostError(Exception):
    """Another worker holds the run now; the current page is rolled back."""


def stale_before(now: datetime) -> datetime:
    return now - timedelta(seconds=settings.connector_sync_stale_seconds)


def _is_postgres(session: AsyncSession) -> bool:
    return bool(session.get_bind().dialect.name == "postgresql")


def _lock_key(kind: str, value: UUID) -> int:
    digest = hashlib.sha256(f"connector_sync_cap:{kind}:{value}".encode()).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


async def _count_leased(
    session: AsyncSession, *, run_id: UUID, column: Any, value: UUID, now: datetime
) -> int:
    result = await session.execute(
        select(func.count(ConnectorSyncRun.id)).where(
            column == value,
            ConnectorSyncRun.id != run_id,
            ConnectorSyncRun.status == RUNNING,
            ConnectorSyncRun.lease_owner.is_not(None),
            ConnectorSyncRun.heartbeat_at >= stale_before(now),
        )
    )
    return int(result.scalar_one())


async def over_cap(session: AsyncSession, run: ConnectorSyncRun, now: datetime) -> str | None:
    """``org_cap`` / ``connection_cap`` when leasing the run would exceed a cap, else None.

    On PostgreSQL a transaction-scoped advisory lock per organization and connection
    serializes concurrent leases, so two workers cannot both take the last slot.
    """
    caps = (
        ("org_cap", "org", settings.connector_sync_max_concurrent_per_org,
         ConnectorSyncRun.organization_id, run.organization_id),
        ("connection_cap", "connection", settings.connector_sync_max_concurrent_per_connection,
         ConnectorSyncRun.connection_id, run.connection_id),
    )  # fmt: skip
    for reason, kind, cap, column, value in caps:
        if cap <= 0:
            continue
        if _is_postgres(session):
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(kind, value)}
            )
        if await _count_leased(session, run_id=run.id, column=column, value=value, now=now) >= cap:
            return reason
    return None


def progress_values(now: datetime) -> dict[str, Any]:
    """What every committed step writes: the run is alive and what went wrong before is over."""
    return {
        "heartbeat_at": now,
        "last_progress_at": now,
        "retry_count": 0,
        "deferral_count": 0,
        "resume_count": 0,
    }


async def hold_for_cap(session: AsyncSession, *, run_id: UUID, until: datetime) -> None:
    """Show that a run waits for a free place, and keep the sweep from sending it again."""
    await session.execute(
        update(ConnectorSyncRun)
        .where(ConnectorSyncRun.id == run_id, ConnectorSyncRun.lease_owner.is_(None))
        .values(heartbeat_at=until, waiting_reason="cap")
        .execution_options(synchronize_session=False)
    )


async def try_lease(session: AsyncSession, *, run_id: UUID, owner: str, now: datetime) -> bool:
    result = await session.execute(
        update(ConnectorSyncRun)
        .where(
            ConnectorSyncRun.id == run_id,
            or_(
                ConnectorSyncRun.status == QUEUED,
                and_(
                    ConnectorSyncRun.status == RUNNING,
                    or_(
                        ConnectorSyncRun.lease_owner.is_(None),
                        ConnectorSyncRun.lease_owner == owner,
                        ConnectorSyncRun.heartbeat_at.is_(None),
                        ConnectorSyncRun.heartbeat_at < stale_before(now),
                    ),
                ),
            ),
        )
        .values(
            status=RUNNING,
            lease_owner=owner,
            heartbeat_at=now,
            started_at=func.coalesce(
                ConnectorSyncRun.started_at, literal(now, type_=DateTime(timezone=True))
            ),
            waiting_reason=None,
            resume_at=None,
            resume_count=case(
                (ConnectorSyncRun.status == QUEUED, 0),
                (ConnectorSyncRun.lease_owner.is_not(None), ConnectorSyncRun.resume_count + 1),
                else_=ConnectorSyncRun.resume_count,
            ),
        )
        .execution_options(synchronize_session=False)
    )
    return bool(getattr(result, "rowcount", 0) == 1)


async def owned_update(
    session: AsyncSession, *, run_id: UUID, owner: str, values: dict[str, Any]
) -> None:
    """Update the run only while ``owner`` holds the lease; raise ``LeaseLostError`` if not."""
    result = await session.execute(
        update(ConnectorSyncRun)
        .where(ConnectorSyncRun.id == run_id, ConnectorSyncRun.lease_owner == owner)
        .values(**values)
        .execution_options(synchronize_session=False)
    )
    if getattr(result, "rowcount", 0) != 1:
        raise LeaseLostError(str(run_id))


async def give_back(session: AsyncSession, *, run_id: UUID, owner: str) -> None:
    """Free the lease of an interrupted run at once instead of after the stale interval."""
    await session.execute(
        update(ConnectorSyncRun)
        .where(ConnectorSyncRun.id == run_id, ConnectorSyncRun.lease_owner == owner)
        .values(lease_owner=None, resume_count=ConnectorSyncRun.resume_count + 1)
        .execution_options(synchronize_session=False)
    )


def _abandoned(now: datetime) -> Any:
    """Running, and nobody works on it: the heartbeat is stale, or a wait is over and the
    message that should have continued the run did not come."""
    last_beat = func.coalesce(
        ConnectorSyncRun.heartbeat_at, ConnectorSyncRun.started_at, ConnectorSyncRun.created_at
    )
    overdue = and_(
        ConnectorSyncRun.lease_owner.is_(None), ConnectorSyncRun.resume_at < now - _RESUME_GRACE
    )
    return and_(ConnectorSyncRun.status == RUNNING, or_(last_beat < stale_before(now), overdue))


def _never_taken(now: datetime) -> Any:
    """Queued, and its message is lost or still far back in the queue.

    The two look the same from here. A second message does no harm (the lease lets one run),
    but many would fill a long queue, so the wait doubles each time. A run that waits for a
    cap moves its heartbeat and is left alone.
    """
    last_sent = func.coalesce(ConnectorSyncRun.heartbeat_at, ConnectorSyncRun.created_at)
    wait = settings.connector_sync_queued_resend_seconds
    overdue = [
        and_(
            ConnectorSyncRun.resume_count == doublings
            if doublings < _RESEND_DOUBLINGS
            else ConnectorSyncRun.resume_count >= doublings,
            last_sent < now - timedelta(seconds=wait * 2**doublings),
        )
        for doublings in range(_RESEND_DOUBLINGS + 1)
    ]
    planned = ConnectorSyncRun.resume_at
    return and_(
        ConnectorSyncRun.status == QUEUED,
        or_(planned <= now, and_(planned.is_(None), or_(*overdue))),
        # Imported or read-only organizations: their runs wait until the organization is active.
        organization_is_active_clause(ConnectorSyncRun.organization_id),
    )


async def reap_stale_runs(session: AsyncSession, *, now: datetime, limit: int) -> list[Any]:
    """Release runs nobody works on; return the (run_id, organization_id) rows to send.

    The heartbeat is set to now, so a run is sent at most once per interval while no worker
    picks it up. A run that waits (``Retry-After``, a pause after an error) has a heartbeat in
    the future and is left alone until then.
    """
    stmt = (
        select(ConnectorSyncRun.id, ConnectorSyncRun.organization_id)
        .where(or_(_abandoned(now), _never_taken(now)))
        .order_by(func.coalesce(ConnectorSyncRun.heartbeat_at, ConnectorSyncRun.created_at).asc())
        .limit(limit)
    )
    if _is_postgres(session):
        stmt = stmt.with_for_update(skip_locked=True, of=ConnectorSyncRun)
    rows = list((await session.execute(stmt)).all())
    if rows:
        await session.execute(
            update(ConnectorSyncRun)
            .where(ConnectorSyncRun.id.in_([row[0] for row in rows]))
            .values(
                lease_owner=None,
                heartbeat_at=now,
                resume_at=None,
                waiting_reason=None,
                resume_count=case(
                    # A released run that nobody took again was not interrupted.
                    (
                        or_(
                            ConnectorSyncRun.status == QUEUED,
                            ConnectorSyncRun.lease_owner.is_not(None),
                        ),
                        ConnectorSyncRun.resume_count + 1,
                    ),
                    else_=ConnectorSyncRun.resume_count,
                ),
            )
            .execution_options(synchronize_session=False)
        )
    return rows


async def count_stalled_runs(session: AsyncSession, *, now: datetime) -> dict[str, int]:
    """Unfinished runs without progress for longer than ``CONNECTOR_SYNC_STALL_SECONDS``."""
    limit = now - timedelta(seconds=settings.connector_sync_stall_seconds)
    last_step = func.coalesce(
        ConnectorSyncRun.last_progress_at, ConnectorSyncRun.started_at, ConnectorSyncRun.created_at
    )
    state = case(
        (ConnectorSyncRun.resume_at > now, "waiting"),
        else_=ConnectorSyncRun.status,
    )
    rows = await session.execute(
        select(state, func.count(ConnectorSyncRun.id))
        .where(ConnectorSyncRun.status.in_((QUEUED, RUNNING)), last_step < limit)
        .group_by(state)
    )
    counts = {"waiting": 0, QUEUED: 0, RUNNING: 0}
    counts.update({name: int(count) for name, count in rows.all()})
    return counts
