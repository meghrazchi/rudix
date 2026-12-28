"""Tell a schedule's owner when its run failed or regressed against the reference (R18-11).

Metric counts and the run id only: no question, answer or document text.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.evaluations.repositories import schedules as repository
from app.domains.evaluations.services.run_comparison import (
    ComparisonInvalidError,
    ComparisonNotFoundError,
    compare_runs,
)
from app.domains.notifications.repositories.notifications import NotificationRepository
from app.models.enums import NotificationEventType, NotificationSeverity
from app.models.evaluation import EvaluationRun

_notifications = NotificationRepository()
_MAX_TARGETS = 6


async def _regressed_metrics(
    session: AsyncSession, *, organization_id: UUID, run: EvaluationRun
) -> int:
    targets = len((run.config or {}).get("comparison_targets") or []) or 1
    regressed: set[str] = set()
    for target_index in range(min(targets, _MAX_TARGETS)):
        try:
            report = await compare_runs(
                session,
                organization_id=organization_id,
                run_id=run.id,
                target_index=target_index,
            )
        except (ComparisonNotFoundError, ComparisonInvalidError):
            continue
        regressed.update(report.get("regressions") or [])
    return len(regressed)


async def report_run(session: AsyncSession, *, organization_id: UUID, schedule_id: UUID) -> int:
    """Check one ended run once; 1 when the owner was notified."""
    row = await repository.get(session, organization_id=organization_id, schedule_id=schedule_id)
    if row is None or row.notify_run_id is None:
        return 0
    run_id, owner_id, name = row.notify_run_id, row.owner_id, row.name
    claimed = await repository.patch(
        session,
        organization_id=organization_id,
        schedule_id=schedule_id,
        values={"notify_run_id": None},
        expected={"notify_run_id": run_id},
    )
    if not claimed:
        await session.rollback()
        return 0
    # The claim is committed before the comparisons, so no row lock is held while they run.
    await session.commit()
    try:
        return await _report(
            session, organization_id=organization_id, run_id=run_id, owner_id=owner_id, name=name
        )
    except Exception:
        await session.rollback()
        # Hand the report back (unless a newer run waits); the row moves to the back.
        await repository.patch(
            session,
            organization_id=organization_id,
            schedule_id=schedule_id,
            values={"notify_run_id": run_id},
            expected={"notify_run_id": None},
        )
        await session.commit()
        raise


async def _report(
    session: AsyncSession,
    *,
    organization_id: UUID,
    run_id: UUID,
    owner_id: UUID | None,
    name: str,
) -> int:
    run = (
        await session.execute(
            select(EvaluationRun).where(
                EvaluationRun.organization_id == organization_id, EvaluationRun.id == run_id
            )
        )
    ).scalar_one_or_none()
    notice: tuple[NotificationEventType, NotificationSeverity, str, str] | None = None
    if run is not None and run.status == "failed":
        notice = (
            NotificationEventType.evaluation_failed,
            NotificationSeverity.error,
            "Scheduled evaluation failed",
            f"The run of the schedule '{name}' could not be completed.",
        )
    elif run is not None and run.status == "completed":
        count = await _regressed_metrics(session, organization_id=organization_id, run=run)
        if count:
            notice = (
                NotificationEventType.evaluation_complete,
                NotificationSeverity.warning,
                "Scheduled evaluation regressed",
                f"{count} metric(s) of the schedule '{name}' are below the reference run.",
            )
    if notice is not None and owner_id is not None:
        event_type, severity, title, message = notice
        await _notifications.create_notification(
            session,
            organization_id=organization_id,
            user_id=owner_id,
            event_type=event_type,
            severity=severity,
            title=title,
            message=message,
            href=f"/evaluations/runs/{run_id}",
            source_id=str(run_id),
        )
    await session.commit()
    return int(notice is not None and owner_id is not None)
