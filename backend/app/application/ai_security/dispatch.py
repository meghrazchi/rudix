"""Finds organizations with waiting activity and processes one of them (R19-02, R19-03).

``dispatch_waiting`` (beat) leases organizations in ``ai_security_engine_state`` and queues one
task each, oldest first, so a busy organization cannot starve the others and a slow queue
does not fill with repeats. ``process_organization`` ingests and evaluates in bounded batches
and asks to be queued again when work remains.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.application.ai_security.detection import evaluate_batch
from app.application.ai_security.emit import PARKED_FROM, TASK_NAME, unparked
from app.application.ai_security.ingest import OrganizationBusyError, SessionFactory, ingest_batch
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import set_lag
from app.db.session import SessionLocal, maintenance_session
from app.domains.ai_security.repositories.activity import ActivityRepository

_logger = get_logger("events.ai_security")
_repository = ActivityRepository()


async def dispatch_waiting(
    send: Callable[[UUID], Any],
    *,
    now: datetime | None = None,
    session_factory: SessionFactory = maintenance_session,
) -> int:
    current = now or datetime.now(UTC)
    async with session_factory() as session, session.begin():
        organizations, oldest, stalled = await _repository.claim_waiting(
            session,
            task_name=TASK_NAME,
            parked_from=PARKED_FROM,
            now=current,
            lease_seconds=settings.ai_security_dispatch_lease_seconds,
            limit=settings.ai_security_dispatch_max_organizations,
        )
    # Waiting in the outbox, or stored but not evaluated (the evaluation keeps failing).
    since = [unparked(oldest)] if oldest is not None else []
    if stalled is not None:
        since.append(stalled if stalled.tzinfo else stalled.replace(tzinfo=UTC))
    set_lag((current - min(since)).total_seconds() if since else 0.0)
    for organization_id in organizations:
        send(organization_id)
    return len(organizations)


async def _release(session_factory: SessionFactory, organization_id: UUID) -> None:
    async with session_factory() as session, session.begin():
        await _repository.release(session, organization_id=organization_id)


async def process_organization(
    organization_id: UUID, *, session_factory: SessionFactory = SessionLocal
) -> bool:
    """Work through the organization's backlog; True when more is left for another run.

    Stored events are evaluated before more are ingested, so detection never falls behind.
    When the evaluation itself fails, the activity is still stored: nothing is lost, and the
    error is raised at the end, so the task fails, the lag grows, and its alert fires.
    """
    more = True
    failure: Exception | None = None
    try:
        for _ in range(settings.ai_security_max_batches_per_run):
            try:
                if failure is None and (
                    await evaluate_batch(organization_id, session_factory=session_factory)
                    >= settings.ai_security_evaluate_batch_size
                ):
                    continue
            except OrganizationBusyError:
                raise
            except Exception as exc:
                failure = exc
            if not await ingest_batch(organization_id, session_factory=session_factory):
                more = False
                break
    except OrganizationBusyError:
        # Another worker holds the lock, maybe only to add topics. Without the lease the
        # dispatcher comes back soon and finds what that worker left.
        _logger.info("ai_security.organization_busy", organization_id=str(organization_id))
        await _release(session_factory, organization_id)
        return False
    if failure is not None:
        # The lease stays, so the next try comes after ``AI_SECURITY_DISPATCH_LEASE_SECONDS``.
        raise failure
    await _release(session_factory, organization_id)
    return more
