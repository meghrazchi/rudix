"""Daily retention and partition upkeep of AI Protect (D29).

Each organization's own window applies by row deletes in short batches; a monthly partition
is dropped whole once even the longest window has passed. Both steps are idempotent: a rerun
finds less or nothing to do.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.ai_security.emit import TASK_NAME
from app.application.ai_security.ingest import SessionFactory
from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_ai_security import RETENTION_ROWS_TOTAL, count
from app.db.ai_activity_partitions import drop_event_partitions, ensure_event_partitions
from app.db.session import maintenance_session
from app.domains.ai_security.repositories.retention import RetentionRepository

_logger = get_logger("events.ai_security")
_repository = RetentionRepository()
_ORGANIZATION_PAGE = 500

DeleteStep = Callable[[AsyncSession, int], Awaitable[int]]


class _Budget:
    """At most ``AI_SECURITY_RETENTION_MAX_BATCHES`` deletes per run; the next run goes on."""

    def __init__(self) -> None:
        self.left = settings.ai_security_retention_max_batches

    async def run(self, session_factory: SessionFactory, record: str, step: DeleteStep) -> int:
        size = settings.ai_security_retention_batch_size
        removed = 0
        while self.left > 0:
            async with session_factory() as session, session.begin():
                deleted = await step(session, size)
            # An organization with nothing to delete costs no budget, so none starves.
            self.left -= 1 if deleted else 0
            removed += deleted
            if deleted < size:
                break
        count(RETENTION_ROWS_TOTAL, removed, record=record)
        return removed


async def ensure_partitions(
    now: datetime | None = None, *, session_factory: SessionFactory = maintenance_session
) -> list[str]:
    async with session_factory() as session, session.begin():
        return await ensure_event_partitions(
            await session.connection(),
            now=now or datetime.now(UTC),
            months_ahead=settings.ai_security_partition_months_ahead,
        )


async def _purge_organization(
    budget: _Budget,
    session_factory: SessionFactory,
    organization_id: UUID,
    event_cutoff: datetime,
    issue_cutoff: datetime,
) -> tuple[int, int]:
    events = await budget.run(
        session_factory,
        "event",
        lambda session, size: _repository.delete_events(
            session, organization_id=organization_id, cutoff=event_cutoff, limit=size
        ),
    )
    issues = await budget.run(
        session_factory,
        "issue",
        lambda session, size: _repository.delete_issues(
            session, organization_id=organization_id, cutoff=issue_cutoff, limit=size
        ),
    )
    return events, issues


async def purge_expired(
    now: datetime | None = None, *, session_factory: SessionFactory = maintenance_session
) -> dict[str, Any]:
    current = now or datetime.now(UTC)
    default_days = settings.ai_security_event_retention_days
    async with session_factory() as session, session.begin():
        longest = await _repository.longest_event_window(session, default=default_days)
        dropped = await drop_event_partitions(
            await session.connection(), cutoff=current - timedelta(days=longest)
        )
    budget = _Budget()
    events = issues = 0
    after: UUID | None = None
    while budget.left > 0:
        async with session_factory() as session, session.begin():
            page = await _repository.organizations(session, after=after, limit=_ORGANIZATION_PAGE)
        for organization_id, event_days, issue_days in page:
            kept_issues = issue_days or settings.ai_security_issue_retention_days
            removed = await _purge_organization(
                budget,
                session_factory,
                organization_id,
                current - timedelta(days=event_days or default_days),
                current - timedelta(days=kept_issues),
            )
            events, issues = events + removed[0], issues + removed[1]
        if len(page) < _ORGANIZATION_PAGE:
            break
        after = page[-1][0]
    rejected = await budget.run(
        session_factory,
        "rejected_payload",
        lambda session, size: _repository.delete_rejected_payloads(
            session,
            task_name=TASK_NAME,
            cutoff=current - timedelta(days=default_days),
            limit=size,
        ),
    )
    result = {
        "partitions_dropped": dropped,
        "events": events,
        "issues": issues,
        "rejected_payloads": rejected,
        "complete": budget.left > 0,
    }
    _logger.info("ai_security.retention_completed", **result)
    return result
