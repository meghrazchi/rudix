"""One delivery of ``evaluations.run`` on the run engine v2 (R18-02).

``drive`` is what the Celery task calls for a v2 run: start (or resume), plan once, work in
batches inside the time budget, then finalize or hand the run to the next delivery. Nothing is
deleted on resume; the unit of progress is the run item.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.domains.evaluations.services.setting_overrides import (
    SettingOverridesBusyError,
    apply_setting_overrides,
)
from app.models.enums import EvaluationRunOutcome as Outcome
from app.models.enums import EvaluationRunStatus as RunStatus
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.config import _parse_uuid, resolve_comparison_targets
from app.workers.evaluation.engine.dispatch import enqueue_run
from app.workers.evaluation.engine.errors import ERROR_RUN_FAILED
from app.workers.evaluation.engine.finalize import finalize_run
from app.workers.evaluation.engine.plan import RunTooLargeError, plan_run
from app.workers.evaluation.engine.stops import StopReason
from app.workers.evaluation.engine.work import work_run, write_progress
from app.workers.evaluation.run import _load_context

_control = RunControlRepository()
_items = RunItemRepository()
_TERMINAL = (
    RunStatus.completed.value,
    RunStatus.failed.value,
    RunStatus.cancelled.value,
)
_OPEN = (RunStatus.queued.value, RunStatus.running.value, RunStatus.cancelling.value)


def _stale(heartbeat: datetime | None) -> bool:
    if heartbeat is None:
        return True
    if heartbeat.tzinfo is None:
        heartbeat = heartbeat.replace(tzinfo=UTC)
    age = datetime.now(UTC) - heartbeat
    return age > timedelta(seconds=settings.evaluation_stuck_run_threshold_seconds)


async def _fail(ctx_org: UUID, run_id: UUID, *, code: str, skip_pending: bool = True) -> bool:
    f = facade()
    async with f.SessionLocal() as session:
        if skip_pending:
            await _items.skip_pending(session, organization_id=ctx_org, run_id=run_id)
        won = await _control.transition(
            session,
            organization_id=ctx_org,
            run_id=run_id,
            from_statuses=_OPEN,
            to_status=RunStatus.failed,
            outcome=Outcome.failed.value,
            error_code=code,
            mark_completed=True,
        )
        await session.commit()
    return won


async def _start(ctx_org: UUID, run_id: UUID, status: str) -> str | None:
    """Move a queued run to running. Returns ``"deferred"`` when the organization is at its
    concurrent run limit, ``"skipped"`` when another delivery moved it first."""
    if status != RunStatus.queued.value:
        return None
    f = facade()
    async with f.SessionLocal() as session:
        active = await _control.count_active_for_org(
            session, organization_id=ctx_org, exclude_run_id=run_id
        )
        if active >= settings.evaluation_max_concurrent_runs_per_org:
            return "deferred"
        won = await _control.transition(
            session,
            organization_id=ctx_org,
            run_id=run_id,
            from_statuses=[RunStatus.queued.value],
            to_status=RunStatus.running,
            mark_started=True,
        )
        await session.commit()
    return None if won else "skipped"


async def _record_stop(org: UUID, run_id: UUID, reason: StopReason) -> None:
    f = facade()
    async with f.SessionLocal() as session:
        await _control.merge_config(
            session,
            organization_id=org,
            run_id=run_id,
            patch={},
            state_patch={"stop_reason": reason.value},
        )
        await _items.skip_pending(session, organization_id=org, run_id=run_id)
        await session.commit()


async def drive(
    evaluation_run_id: str,
    *,
    request_id: str | None,
    organization_id: str | None,
    user_id: str | None,
) -> dict[str, Any]:
    f = facade()
    try:
        run_id = _parse_uuid(evaluation_run_id)
    except ValueError as exc:
        raise PermanentTaskError(f"Invalid evaluation_run_id: {evaluation_run_id}") from exc
    ctx, documents = await _load_context(
        evaluation_run_id,
        run_id,
        request_id=request_id,
        organization_id=organization_id,
        user_id=user_id,
    )
    org = ctx.owner_organization_id
    result: dict[str, Any] = {"evaluation_run_id": evaluation_run_id}
    async with f.SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=run_id)
    if run is None:
        raise PermanentTaskError(f"Evaluation run not found: {evaluation_run_id}")
    if run.status in _TERMINAL:
        return {**result, "status": "skipped"}

    started = await _start(org, run_id, run.status)
    if started == "deferred":
        await enqueue_run(
            evaluation_run_id,
            organization_id=organization_id,
            user_id=user_id,
            request_id=request_id,
            countdown=settings.evaluation_run_defer_seconds,
        )
        return {**result, "status": RunStatus.queued.value, "deferred": True}
    if started == "skipped":
        return {**result, "status": "skipped"}
    if run.status == RunStatus.queued.value:
        log_evaluation_event(
            event="evaluation.run.started",
            status_code=RunStatus.running.value,
            organization_id=ctx.log_organization_id,
            user_id=user_id,
            job_id=evaluation_run_id,
            request_id=request_id,
            engine="v2",
        )
    elif _stale(run.heartbeat_at):
        # A previous delivery died: its items are no longer being worked on.
        async with f.SessionLocal() as session:
            await _items.release_running(
                session,
                organization_id=org,
                run_id=run_id,
                max_attempts=settings.evaluation_item_max_attempts,
            )
            await session.commit()

    targets = resolve_comparison_targets(ctx.run_config)
    try:
        await plan_run(ctx, targets)
    except RunTooLargeError as exc:
        await _fail(org, run_id, code=exc.code)
        return {**result, "status": RunStatus.failed.value, "outcome": Outcome.failed.value}

    try:
        with apply_setting_overrides(dict(ctx.run_config.setting_overrides)):
            reason = await work_run(ctx, targets)
    except SettingOverridesBusyError as exc:
        raise TransientTaskError(
            f"Evaluation setting overrides are in use; run {evaluation_run_id} will retry"
        ) from exc

    if reason is StopReason.time:
        await enqueue_run(
            evaluation_run_id,
            organization_id=organization_id,
            user_id=user_id,
            request_id=request_id,
        )
        return {**result, "status": RunStatus.running.value, "continued": True}
    if reason is not StopReason.drained:
        await _record_stop(org, run_id, reason)
    await write_progress(ctx)
    final = await finalize_run(ctx, documents, targets)
    if final is None:
        # Items of another delivery are still running; that delivery (or recovery) finalizes.
        return {**result, "status": RunStatus.running.value, "waiting": True}
    return {**result, **final}


def drive_sync(
    evaluation_run_id: str,
    *,
    request_id: str | None,
    organization_id: str | None,
    user_id: str | None,
) -> dict[str, Any]:
    return facade()._run(
        drive(
            evaluation_run_id,
            request_id=request_id,
            organization_id=organization_id,
            user_id=user_id,
        )
    )


async def mark_terminal_failure(evaluation_run_id: str) -> bool:
    """Task retries are exhausted: fail a v2 run and skip its pending items. False for a run
    that is not on this engine (the caller keeps the single task behaviour)."""
    f = facade()
    run_id = _parse_uuid(evaluation_run_id)
    async with f.SessionLocal() as session:
        run = await f._evaluation_repository.get_evaluation_run(session, evaluation_run_id=run_id)
        if run is None or (run.config or {}).get("run_engine") != "v2":
            return False
        evaluation_set = await f._evaluation_repository.get_evaluation_set_by_id(
            session, evaluation_set_id=run.evaluation_set_id
        )
    if evaluation_set is None:
        return False
    await _fail(evaluation_set.organization_id, run_id, code=ERROR_RUN_FAILED)
    return True
