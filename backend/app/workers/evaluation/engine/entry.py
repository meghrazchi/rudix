"""One delivery of ``evaluations.run`` on the run engine v2 (R18-02).

``drive`` is what the Celery task calls for a v2 run: take the run lease (a delivery that does
not get it exits without doing anything and without re-enqueueing), start or resume, plan once,
work in batches inside the time budget, then finalize or hand the run to the next delivery.
Nothing is deleted on resume; the unit of progress is the run item.
"""

from __future__ import annotations

import math
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from app.application.evaluations.progress import publish_run
from app.core.config import settings
from app.core.logging import log_evaluation_event
from app.core.metrics_evaluation import record_queue_wait, record_run_final
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.domains.evaluations.repositories.run_items import RunItemRepository
from app.domains.evaluations.repositories.run_lease import lease_remaining_seconds
from app.domains.evaluations.services.setting_overrides import (
    SettingOverridesBusyError,
    apply_setting_overrides,
)
from app.models.enums import EvaluationRunOutcome as Outcome
from app.models.enums import EvaluationRunStatus as RunStatus
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.evaluation import facade
from app.workers.evaluation.config import _parse_uuid
from app.workers.evaluation.engine.dispatch import enqueue_run
from app.workers.evaluation.engine.errors import ERROR_RUN_FAILED
from app.workers.evaluation.engine.finalize import finalize_run
from app.workers.evaluation.engine.indexes import cleanup_run_indexes
from app.workers.evaluation.engine.judging import prepare_judge
from app.workers.evaluation.engine.lease import LeaseLostError, hold_lease
from app.workers.evaluation.engine.plan import RunRejectedError, plan_run
from app.workers.evaluation.engine.stops import StopReason
from app.workers.evaluation.engine.targets import run_targets
from app.workers.evaluation.engine.work import release_orphans, work_run, write_progress
from app.workers.evaluation.run import _effective_overrides, _load_context

ERROR_PRINCIPAL_MISSING = "principal_missing"
_control = RunControlRepository()
_items = RunItemRepository()
_TERMINAL = (
    RunStatus.completed.value,
    RunStatus.failed.value,
    RunStatus.cancelled.value,
)
_OPEN = (RunStatus.queued.value, RunStatus.running.value, RunStatus.cancelling.value)


async def _fail(
    org: UUID, run_id: UUID, *, code: str, user_id: str | None = None, request_id: str | None = None
) -> bool:
    """Fail the run (only if it is still open), skip pending items, remove the eval index."""
    f = facade()
    async with f.SessionLocal() as session:
        await _items.skip_pending(session, organization_id=org, run_id=run_id)
        won = await _control.transition(
            session,
            organization_id=org,
            run_id=run_id,
            from_statuses=_OPEN,
            to_status=RunStatus.failed,
            outcome=Outcome.failed.value,
            error_code=code,
            mark_completed=True,
        )
        await session.commit()
    if won:
        record_run_final(Outcome.failed.value)
        await publish_run(org, run_id, status=RunStatus.failed.value)
    await cleanup_run_indexes(org, run_id, user_id=user_id, request_id=request_id)
    return won


async def _start(org: UUID, run_id: UUID, status: str) -> str | None:
    """Move a queued run to running. Returns ``"deferred"`` when the organization is at its
    concurrent run limit, ``"skipped"`` when another delivery moved it first."""
    if status != RunStatus.queued.value:
        return None
    f = facade()
    window = timedelta(seconds=settings.evaluation_active_run_window_seconds)
    async with f.SessionLocal() as session:
        active = await _control.count_active_for_org(
            session,
            organization_id=org,
            exclude_run_id=run_id,
            seen_after=datetime.now(UTC) - window,
        )
        if active >= settings.evaluation_max_concurrent_runs_per_org:
            # A deferred run shows a sign of life, so recovery does not treat it as stuck.
            await _control.merge_config(
                session, organization_id=org, run_id=run_id, patch={}, touch_heartbeat=True
            )
            await session.commit()
            return "deferred"
        won = await _control.transition(
            session,
            organization_id=org,
            run_id=run_id,
            from_statuses=[RunStatus.queued.value],
            to_status=RunStatus.running,
            mark_started=True,
        )
        await session.commit()
    if won:
        await publish_run(org, run_id, status=RunStatus.running.value)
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


async def _submitter(
    run_id: UUID, user_id: str | None, request_id: str | None
) -> tuple[str | None, str | None]:
    """Who started the run: the stored values win over a later delivery without them."""
    f = facade()
    async with f.SessionLocal() as session:
        run = await f._evaluation_repository.get_evaluation_run(session, evaluation_run_id=run_id)
    state = engine_state_of(run) if run is not None else {}
    return user_id or state.get("user_id"), request_id or state.get("request_id")


async def drive(
    evaluation_run_id: str,
    *,
    request_id: str | None,
    organization_id: str | None,
    user_id: str | None,
) -> dict[str, Any]:
    try:
        run_id = _parse_uuid(evaluation_run_id)
    except ValueError as exc:
        raise PermanentTaskError(f"Invalid evaluation_run_id: {evaluation_run_id}") from exc
    user_id, request_id = await _submitter(run_id, user_id, request_id)
    ctx, documents = await _load_context(
        evaluation_run_id,
        run_id,
        request_id=request_id,
        organization_id=organization_id,
        user_id=user_id,
        pin_dataset=True,
    )
    org = ctx.owner_organization_id
    result: dict[str, Any] = {"evaluation_run_id": evaluation_run_id}
    try:
        async with hold_lease(organization_id=org, run_id=run_id) as lease:
            if lease.acquired:
                return await _drive_with_lease(
                    ctx, documents, lease, result, organization_id, user_id, request_id
                )
    except LeaseLostError:
        pass
    # Another delivery owns the run. It may be a dead worker whose lease has not expired yet,
    # so this one comes back when the lease would have, instead of ending with nothing queued.
    await _come_back(
        ctx,
        organization_id=organization_id,
        user_id=user_id,
        request_id=request_id,
    )
    return {**result, "status": "busy"}


async def _come_back(
    ctx: Any, *, organization_id: str | None, user_id: str | None, request_id: str | None
) -> None:
    async with facade().SessionLocal() as session:
        run = await _control.get(
            session, organization_id=ctx.owner_organization_id, run_id=ctx.parsed_run_id
        )
    if run is None or run.status in _TERMINAL:
        return
    remaining = lease_remaining_seconds(engine_state_of(run))
    cap = settings.evaluation_run_lease_seconds
    await enqueue_run(
        ctx.evaluation_run_id,
        organization_id=organization_id,
        user_id=user_id,
        request_id=request_id,
        countdown=max(1, min(cap, math.ceil(remaining) + 1)),
    )


async def _drive_with_lease(
    ctx: Any,
    documents: Any,
    lease: Any,
    result: dict[str, Any],
    organization_id: str | None,
    user_id: str | None,
    request_id: str | None,
) -> dict[str, Any]:
    org, run_id = ctx.owner_organization_id, ctx.parsed_run_id
    evaluation_run_id = ctx.evaluation_run_id
    async with facade().SessionLocal() as session:
        run = await _control.get(session, organization_id=org, run_id=run_id)
    if run is None:
        raise PermanentTaskError(f"Evaluation run not found: {evaluation_run_id}")
    if run.status in _TERMINAL:
        return {**result, "status": "skipped"}
    if ctx.pipeline_principal is not None and ctx.pipeline_principal.usage_user_id is None:
        # The chat pipeline needs the user who started the run; no elevated fallback.
        await _fail(org, run_id, code=ERROR_PRINCIPAL_MISSING, user_id=user_id)
        return {**result, "status": RunStatus.failed.value, "outcome": Outcome.failed.value}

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
        if run.started_at is None:  # a retried run waited once, not since it was created
            record_queue_wait(run.created_at)
        log_evaluation_event(
            event="evaluation.run.started",
            status_code=RunStatus.running.value,
            organization_id=ctx.log_organization_id,
            user_id=user_id,
            job_id=evaluation_run_id,
            request_id=request_id,
            engine="v2",
        )
    # The lease holder owns every running item: those left by a dead delivery go back.
    await release_orphans(ctx)

    targets = run_targets(ctx)
    ctx.judge = await prepare_judge(ctx)
    try:
        await plan_run(ctx, targets)
    except RunRejectedError as exc:
        await _fail(org, run_id, code=exc.code, user_id=user_id, request_id=request_id)
        return {**result, "status": RunStatus.failed.value, "outcome": Outcome.failed.value}

    try:
        with apply_setting_overrides(_effective_overrides(ctx)):
            reason = await work_run(ctx, targets, lease)
    except SettingOverridesBusyError as exc:
        raise TransientTaskError(
            f"Evaluation setting overrides are in use; run {evaluation_run_id} will retry"
        ) from exc

    if reason is StopReason.time:
        # Free the run first: the next slice must find no lease, not a live one.
        await lease.release()
        await enqueue_run(
            evaluation_run_id,
            organization_id=organization_id,
            user_id=user_id,
            request_id=request_id,
        )
        return {**result, "status": RunStatus.running.value, "continued": True}
    if reason is not StopReason.drained:
        await _record_stop(org, run_id, reason)
    lease.check()
    await write_progress(ctx)
    final = await finalize_run(ctx, documents, targets)
    if final is None:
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
    """Task retries are exhausted: fail a v2 run (a guarded move, a finished run stays as it
    is), skip its pending items and remove its eval index. False for a run that is not on
    this engine (the caller keeps the single task behaviour)."""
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
    state = engine_state_of(run)
    await _fail(
        evaluation_set.organization_id,
        run_id,
        code=ERROR_RUN_FAILED,
        user_id=state.get("user_id"),
        request_id=state.get("request_id"),
    )
    return True


async def is_v2_run(evaluation_run_id: str) -> bool:
    """Whether the run's stored engine marker is v2 (the single task path never touches it)."""
    f = facade()
    run_id = _parse_uuid(evaluation_run_id)
    async with f.SessionLocal() as session:
        run = await f._evaluation_repository.get_evaluation_run(session, evaluation_run_id=run_id)
    return run is not None and (run.config or {}).get("run_engine") == "v2"
