"""The last step of a run: check again, then save everything or nothing (AU-03, AU-05).

One transaction holds the organization's settings row, the run, and the automation, in that
order. It writes only while the run is still ``running`` under this worker's lease, so a slow
worker cannot write over a new one. Documents a part was made from are locked and checked
once more: a part whose document was deleted or is no longer readable is dropped.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.automations.budget_notice import warn_about_budget
from app.application.automations.pausing import pause
from app.application.automations.spending import Spending
from app.application.realtime.publisher import record_realtime_event
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.automations.errors import LeaseLost, RunFailed, RunStopped
from app.domains.automations.recipes.base import Outcome, Part, Recipe, SeenUpdate
from app.domains.automations.repositories import automations, runs
from app.domains.automations.schemas.choices import Schedule
from app.domains.automations.services.budget import lock_organization, settle
from app.domains.automations.services.owner import Owner
from app.domains.automations.services.reading import readable_documents
from app.domains.automations.services.times import aware, news_gap
from app.domains.realtime.events import automation_event
from app.models.automation import (
    Automation,
    AutomationOrgSettings,
    AutomationRun,
    AutomationRunKind,
    AutomationRunStatus,
    AutomationSeenDocument,
    AutomationTrigger,
)
from app.models.automation_result import (
    AutomationResult,
    AutomationResultKind,
    AutomationResultPart,
    AutomationResultSource,
)
from app.models.document import Document

DELIVER_TASK = "automations.deliver"
# A planned run that starts later than this is marked as late.
LATE_AFTER = timedelta(hours=1)
_BATCH = 500

CheckAgain = Callable[..., Awaitable[tuple[Recipe, Owner]]]


@dataclass(frozen=True)
class RunEnd:
    run_id: UUID
    organization_id: UUID
    lease: str
    spending: Spending


async def _own_run(
    session: AsyncSession, end: RunEnd
) -> tuple[AutomationOrgSettings, AutomationRun, Automation]:
    """The locked rows, or ``LeaseLost`` when this worker no longer owns the run."""
    row = await lock_organization(session, organization_id=end.organization_id)
    run = await runs.get(session, organization_id=end.organization_id, run_id=end.run_id, lock=True)
    if (
        run is None
        or run.lease_owner != end.lease
        or run.status != AutomationRunStatus.running.value
    ):
        await session.rollback()
        raise LeaseLost
    automation = await automations.get(
        session,
        organization_id=end.organization_id,
        automation_id=run.automation_id,
        lock=True,
    )
    assert automation is not None
    return row, run, automation


def _close(row: AutomationOrgSettings, run: AutomationRun, end: RunEnd, *, now: datetime) -> None:
    """Book tokens and money of this attempt and give the lease back."""
    spending = end.spending
    if spending.reserved:
        settle(row, run, spent=spending.cost_usd, now=now)
    run.model_calls += spending.calls
    run.input_tokens += spending.input_tokens
    run.output_tokens += spending.output_tokens
    run.lease_owner = run.lease_expires_at = None


def _announce(
    session: AsyncSession,
    run: AutomationRun,
    automation: Automation,
    *,
    result_id: UUID | None = None,
) -> None:
    """Tell the owner's open pages after the commit; IDs and status only."""
    record_realtime_event(
        session,
        automation_event(
            organization_id=run.organization_id,
            automation_id=automation.id,
            run_id=run.id,
            status=run.status,
            owner_id=automation.owner_id,
            result_id=result_id,
        ),
    )


async def _readable_parts(
    session: AsyncSession,
    parts: tuple[Part, ...],
    *,
    principal: AuthenticatedPrincipal,
    organization_id: UUID,
) -> tuple[list[Part], set[UUID]]:
    """The parts to save, and the documents that were lost while the recipe worked."""
    ids = sorted({source.document_id for part in parts for source in part.sources}, key=str)
    if ids:
        # Held until the commit: a deletion waits and then finds the new source rows.
        await session.execute(
            select(Document.id)
            .where(Document.organization_id == organization_id, Document.id.in_(ids))
            .order_by(Document.id)
            .with_for_update(read=True)
        )
    readable = await readable_documents(
        session, principal=principal, organization_id=organization_id, document_ids=ids
    )
    kept = [part for part in parts if all(s.document_id in readable for s in part.sources)]
    return kept, {document_id for document_id in ids if document_id not in readable}


async def _save_seen(
    session: AsyncSession,
    automation: Automation,
    seen: SeenUpdate,
    lost: set[UUID] | frozenset[UUID] = frozenset(),
) -> None:
    """Write only the difference to what was remembered. ``lost`` documents were not told, for
    example because they are being indexed again: they stay as they were for the next run."""
    rows = await session.execute(
        select(AutomationSeenDocument.document_id, AutomationSeenDocument.marker).where(
            AutomationSeenDocument.automation_id == automation.id
        )
    )
    before = {row[0]: row[1] for row in rows.all()}
    stale = [d for d, m in before.items() if d not in lost and seen.markers.get(d) != m]
    for start in range(0, len(stale), _BATCH):
        await session.execute(
            delete(AutomationSeenDocument).where(
                AutomationSeenDocument.automation_id == automation.id,
                AutomationSeenDocument.document_id.in_(stale[start : start + _BATCH]),
            )
        )
    added = [d for d, m in seen.markers.items() if d not in lost and before.get(d) != m]
    for start in range(0, len(added), _BATCH):
        batch = added[start : start + _BATCH]
        # A document deleted meanwhile has no row any more and cannot be remembered.
        existing = await session.execute(select(Document.id).where(Document.id.in_(batch)))
        session.add_all(
            AutomationSeenDocument(
                automation_id=automation.id,
                document_id=document_id,
                organization_id=automation.organization_id,
                marker=seen.markers[document_id],
            )
            for document_id in existing.scalars().all()
        )
        await session.flush()


async def _write_result(
    session: AsyncSession,
    *,
    automation: Automation,
    run: AutomationRun,
    owner: Owner,
    outcome: Outcome,
    parts: list[Part],
    now: datetime,
) -> AutomationResult:
    preview = run.kind == AutomationRunKind.preview.value
    news = outcome.news and bool(parts)
    kind = AutomationResultKind.news if news else AutomationResultKind.nothing_new
    lifetime = (
        timedelta(hours=settings.automation_preview_retention_hours)
        if preview
        else timedelta(days=settings.automation_result_retention_days)
    )
    planned = run.kind in (AutomationRunKind.schedule.value, AutomationRunKind.event.value)
    result = AutomationResult(
        organization_id=automation.organization_id,
        automation_id=automation.id,
        run_id=run.id,
        owner_id=owner.user_id,
        kind=(AutomationResultKind.preview if preview else kind).value,
        summary_counts=dict(outcome.counts) | {"documents_checked": outcome.documents_checked},
        late=planned and now - aware(run.planned_for) > LATE_AFTER,
        created_at=now,
        expires_at=now + lifetime,
    )
    session.add(result)
    await session.flush()
    for position, part in enumerate(parts):
        row = AutomationResultPart(
            organization_id=automation.organization_id,
            result_id=result.id,
            position=position,
            type=part.type.value,
            content=part.content,
            source_count=len(part.sources),
        )
        session.add(row)
        await session.flush()
        session.add_all(
            AutomationResultSource(
                organization_id=automation.organization_id,
                part_id=row.id,
                document_id=source.document_id,
                cited=source.cited,
            )
            for source in part.sources
        )
    return result


def _remember(automation: Automation, run: AutomationRun, outcome: Outcome, now: datetime) -> None:
    automation.last_success_at, automation.failure_count = now, 0
    automation.last_fingerprint = outcome.fingerprint
    if outcome.memory is not None:
        automation.memory = dict(outcome.memory)
    if run.outcome_code != "news":
        return
    automation.last_news_at = now
    if (
        automation.trigger_type == AutomationTrigger.event.value
        and automation.next_run_at is not None
    ):
        gap = news_gap(Schedule.model_validate(automation.schedule))
        automation.next_run_at = max(aware(automation.next_run_at), now + gap)


async def save_outcome(
    session: AsyncSession, end: RunEnd, *, outcome: Outcome, now: datetime, check: CheckAgain
) -> str:
    """Save the result with memory, cost, and notice. Raises ``RunStopped`` when a switch,
    the owner, or the automation changed while the recipe worked."""
    row, run, automation = await _own_run(session, end)
    preview = run.kind == AutomationRunKind.preview.value
    try:
        _, owner = await check(session, automation=automation, preview=preview)
    except RunStopped:
        await session.rollback()
        raise
    if automation.revision != run.revision:
        await session.rollback()
        raise RunFailed("edited")  # tried again with the new settings
    parts, lost = await _readable_parts(
        session,
        outcome.parts,
        principal=owner.principal,
        organization_id=end.organization_id,
    )
    _close(row, run, end, now=now)
    run.status, run.finished_at = AutomationRunStatus.finished.value, now
    run.outcome_code = "news" if outcome.news and parts else "nothing_new"
    run.fingerprint = outcome.fingerprint
    run.documents_checked = outcome.documents_checked
    run.documents_changed = outcome.documents_changed
    result = await _write_result(
        session,
        automation=automation,
        run=run,
        owner=owner,
        outcome=outcome,
        parts=parts,
        now=now,
    )
    automation.last_run_at, automation.last_outcome_code = now, run.outcome_code
    # Also for a preview: turned on, it becomes the first result, and the next run starts here.
    _remember(automation, run, outcome, now)
    if outcome.seen is not None:
        await _save_seen(session, automation, outcome.seen, lost)
    if not preview:
        if run.outcome_code == "news" or automation.notify_when_empty:
            await outbox.enqueue(
                session,
                organization_id=end.organization_id,
                task_name=DELIVER_TASK,
                kwargs={
                    "result_id": str(result.id),
                    "organization_id": str(end.organization_id),
                },
                queue=settings.celery_queue_automations,
                dedupe_key=f"automations:deliver:{result.id}",
            )
    await warn_about_budget(session, row, now=now)
    _announce(session, run, automation, result_id=result.id)
    code = run.outcome_code
    await session.commit()
    await outbox.publish_after_commit(session)
    return code


async def save_stop(session: AsyncSession, end: RunEnd, *, stop: RunStopped, now: datetime) -> str:
    try:
        row, run, automation = await _own_run(session, end)
    except LeaseLost:
        return "lease_lost"
    _close(row, run, end, now=now)
    run.status, run.outcome_code, run.finished_at = stop.status, stop.code, now
    automation.last_run_at, automation.last_outcome_code = now, stop.code
    if stop.code == "budget_reached":
        await warn_about_budget(session, row, now=now, reached=True)
    if stop.pause:
        await pause(session, automation, reason=stop.code, now=now)
    _announce(session, run, automation)
    await session.commit()
    return stop.code


async def save_failure(
    session: AsyncSession,
    end: RunEnd,
    *,
    failure: RunFailed,
    now: datetime,
    retry_at: Callable[[int, datetime], datetime],
) -> str:
    try:
        row, run, automation = await _own_run(session, end)
    except LeaseLost:
        return "lease_lost"
    _close(row, run, end, now=now)
    await fail_or_retry(session, run, automation, failure=failure, now=now, retry_at=retry_at)
    await session.commit()
    return failure.code


async def fail_or_retry(
    session: AsyncSession,
    run: AutomationRun,
    automation: Automation,
    *,
    failure: RunFailed,
    now: datetime,
    retry_at: Callable[[int, datetime], datetime],
) -> None:
    """Queue the run again, or end it. Somebody who waits for a preview is told at once."""
    planned = run.kind in (AutomationRunKind.schedule.value, AutomationRunKind.event.value)
    run.outcome_code = failure.code
    if failure.retry and planned and run.attempt < settings.automation_max_attempts:
        run.status, run.retry_at = AutomationRunStatus.queued.value, retry_at(run.attempt, now)
        return
    run.status, run.finished_at = AutomationRunStatus.failed.value, now
    _announce(session, run, automation)
    automation.last_run_at, automation.last_outcome_code = now, "failed"
    if not planned:
        return
    automation.failure_count += 1
    if automation.failure_count >= settings.automation_failures_before_pause:
        await pause(session, automation, reason="failing", now=now)
