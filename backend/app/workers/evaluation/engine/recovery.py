"""Stuck-run recovery, the body of the beat task ``evaluations.runs.recover`` (R18-02).

A v2 run whose last sign of life (heartbeat, else last update) is older than
``EVALUATION_STUCK_RUN_THRESHOLD_SECONDS`` lost its worker. Its running items go back to
pending (or error as ``worker_lost`` when out of attempts) and the run is enqueued again, up
to ``EVALUATION_STUCK_RUN_MAX_RECOVERIES`` times; then it fails with ``worker_lost``. Runs of
the single task engine are left alone. The session is a maintenance session (all
organizations); every write still filters by the run's organization.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import select

from app.core.config import settings
from app.core.logging import get_logger
from app.core.metrics_evaluation import record_recovery, record_run_final
from app.db.session import maintenance_session
from app.domains.evaluations.repositories.run_control import (
    ENGINE_V2,
    RunControlRepository,
    engine_state_of,
    run_engine_of,
)
from app.domains.evaluations.repositories.run_items import ERROR_WORKER_LOST, RunItemRepository
from app.domains.evaluations.repositories.run_lease import lease_is_live
from app.models.enums import EvaluationRunOutcome as Outcome
from app.models.enums import EvaluationRunStatus as RunStatus
from app.models.evaluation import EvaluationSet
from app.workers.evaluation.engine.dispatch import enqueue_run
from app.workers.evaluation.engine.indexes import cleanup_run_indexes
from app.workers.evaluation.engine.retention import prune_judge_cache

logger = get_logger("evaluation.recovery")
_control = RunControlRepository()
_items = RunItemRepository()
_OPEN = (RunStatus.queued.value, RunStatus.running.value, RunStatus.cancelling.value)
_BATCH = 100


async def _recover_one(
    session: Any, run_id: UUID, set_id: UUID, state: dict[str, Any], counts: dict[str, int]
) -> None:
    owner = (
        await session.execute(
            select(EvaluationSet.organization_id).where(EvaluationSet.id == set_id)
        )
    ).scalar_one_or_none()
    if owner is None:
        return
    # The candidate list was read without a lock: look again, under the row lock, at the
    # lease and the run, so a delivery that took the run since is left alone.
    locked = await _control.get(session, organization_id=owner, run_id=run_id, for_update=True)
    if locked is None or locked.status not in _OPEN:
        await session.rollback()
        return
    state = engine_state_of(locked)
    if lease_is_live(state):
        # A delivery still holds the run (it renews the lease while it works): not stuck.
        await session.rollback()
        return
    user_id = state.get("user_id")
    request_id = state.get("request_id")
    recoveries = int(state.get("recoveries", 0))
    if recoveries >= settings.evaluation_stuck_run_max_recoveries:
        await _items.release_running(session, organization_id=owner, run_id=run_id, max_attempts=0)
        await _items.skip_pending(session, organization_id=owner, run_id=run_id)
        won = await _control.transition(
            session,
            organization_id=owner,
            run_id=run_id,
            from_statuses=_OPEN,
            to_status=RunStatus.failed,
            outcome=Outcome.failed.value,
            error_code=ERROR_WORKER_LOST,
            mark_completed=True,
        )
        await session.commit()
        await cleanup_run_indexes(owner, run_id, user_id=user_id, request_id=request_id)
        if won:
            counts["failed"] += 1
            record_recovery("failed")
            record_run_final(Outcome.failed.value)
            logger.warning(
                "evaluation.recovery.failed",
                run_id=str(run_id),
                organization_id=str(owner),
                error_code=ERROR_WORKER_LOST,
            )
        return
    await _items.release_running(
        session,
        organization_id=owner,
        run_id=run_id,
        max_attempts=settings.evaluation_item_max_attempts,
    )
    await _control.merge_config(
        session,
        organization_id=owner,
        run_id=run_id,
        patch={},
        state_patch={"recoveries": recoveries + 1},
    )
    # The heartbeat restarts the clock, so the next pass leaves the run alone for a while.
    await _control.heartbeat(session, organization_id=owner, run_id=run_id)
    await session.commit()
    await enqueue_run(
        str(run_id), organization_id=str(owner), user_id=user_id, request_id=request_id
    )
    counts["requeued"] += 1
    record_recovery("requeued")
    logger.info("evaluation.recovery.requeued", run_id=str(run_id), organization_id=str(owner))


async def recover_stuck_runs(
    *, now: datetime | None = None, session_factory: Callable[[], Any] | None = None
) -> dict[str, int]:
    current = now or datetime.now(tz=UTC)
    before = current - timedelta(seconds=settings.evaluation_stuck_run_threshold_seconds)
    counts = {"requeued": 0, "failed": 0}
    factory = session_factory or maintenance_session_factory
    async with factory() as session:
        stale = await _control.list_stale(session, before=before, limit=_BATCH)
        # Plain values first: a commit expires the loaded rows.
        candidates = [
            (run.id, run.evaluation_set_id, engine_state_of(run))
            for run in stale
            if run_engine_of(run) == ENGINE_V2
        ]
        for run_id, set_id, state in candidates:
            await _recover_one(session, run_id, set_id, state, counts)
        # R18-06: one bounded batch of expired judge verdicts per beat.
        await prune_judge_cache(session, now=current)
    return counts


def maintenance_session_factory() -> Any:
    return maintenance_session()
