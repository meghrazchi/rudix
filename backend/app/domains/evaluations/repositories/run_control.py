"""Run level state of the evaluation run engine v2 (R18-02).

Status moves are conditional ``UPDATE ... WHERE status IN (...)`` statements, so two workers
(a duplicate delivery, the stuck-run task) never both win one transition. Everything that takes
an ``organization_id`` filters by the tenant of the run through its dataset, which also covers
runs created before ``evaluation_runs.organization_id`` existed.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, cast
from uuid import UUID

from sqlalchemy import CursorResult, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.enums import EvaluationRunStatus as RunStatus
from app.models.evaluation import EvaluationRun, EvaluationSet

ENGINE_KEY = "run_engine"
ENGINE_STATE_KEY = "engine_state"
ENGINE_V1 = "v1"
ENGINE_V2 = "v2"

_ACTIVE = (RunStatus.running.value, RunStatus.cancelling.value)
_OPEN = (RunStatus.queued.value, *_ACTIVE)


def _in_org(organization_id: UUID) -> Any:
    return EvaluationRun.evaluation_set_id.in_(
        select(EvaluationSet.id).where(EvaluationSet.organization_id == organization_id)
    )


class RunControlRepository:
    async def get(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        for_update: bool = False,
    ) -> EvaluationRun | None:
        """The run of this organization. ``for_update`` takes a row lock until the commit
        (PostgreSQL; SQLite has one writer) for read-modify-write of ``config``."""
        statement = select(EvaluationRun).where(
            EvaluationRun.id == run_id, _in_org(organization_id)
        )
        if for_update:
            statement = statement.with_for_update().execution_options(populate_existing=True)
        return (await session.execute(statement)).scalar_one_or_none()

    async def transition(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        from_statuses: Iterable[str],
        to_status: RunStatus,
        outcome: str | None = None,
        error_code: str | None = None,
        mark_started: bool = False,
        mark_completed: bool = False,
    ) -> bool:
        """Move the run when it is in one of ``from_statuses``; False if another worker won."""
        values: dict[str, Any] = {"status": to_status.value}
        now = datetime.now(UTC)
        if outcome is not None:
            values["outcome"] = outcome
        if error_code is not None:
            values["error_code"] = error_code
        if mark_completed:
            values["completed_at"] = now
        if mark_started:
            values["started_at"] = func.coalesce(EvaluationRun.started_at, now)
            values["heartbeat_at"] = now
        result = await session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                EvaluationRun.status.in_(list(from_statuses)),
                _in_org(organization_id),
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        return _rowcount(result) == 1

    async def heartbeat(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> None:
        await session.execute(
            update(EvaluationRun)
            .where(EvaluationRun.id == run_id, _in_org(organization_id))
            .values(heartbeat_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )

    async def write_progress(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        items_total: int,
        items_done: int,
        items_errored: int,
        usage: tuple[int, int, Decimal],
    ) -> None:
        """Counters and usage totals; also the heartbeat. Idempotent (absolute values)."""
        await session.execute(
            update(EvaluationRun)
            .where(EvaluationRun.id == run_id, _in_org(organization_id))
            .values(
                items_total=items_total,
                items_done=items_done,
                items_errored=items_errored,
                total_input_tokens=usage[0],
                total_output_tokens=usage[1],
                total_cost_usd=usage[2],
                heartbeat_at=datetime.now(UTC),
            )
            .execution_options(synchronize_session=False)
        )

    async def set_identity(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        executor: str,
        fingerprint: dict[str, Any],
        config_hash: str,
        dataset_version_id: UUID | None = None,
    ) -> None:
        """What the run measures (R18-03): executor, fingerprint and its hash; the pinned
        dataset version when there is one. Written once (only while ``config_hash`` is empty),
        so a deploy in the middle of a run, or a second plan delivery, never rewrites it."""
        values: dict[str, Any] = {
            "executor": executor,
            "fingerprint": fingerprint,
            "config_hash": config_hash,
        }
        if dataset_version_id is not None:
            values["dataset_version_id"] = dataset_version_id
        await session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                _in_org(organization_id),
                EvaluationRun.config_hash.is_(None),
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )

    async def merge_config(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        run_id: UUID,
        patch: dict[str, Any],
        state_patch: dict[str, Any] | None = None,
        touch_heartbeat: bool = False,
    ) -> None:
        """Merge ``patch`` into ``config`` and ``state_patch`` into ``config.engine_state``.

        The run row is locked first, so two writers never lose each other's keys. A
        ``metrics_summary`` in the patch is also written to the ``summary`` column."""
        run = await self.get(
            session, organization_id=organization_id, run_id=run_id, for_update=True
        )
        if run is None:
            return
        config = dict(run.config) if isinstance(run.config, dict) else {}
        config.update(patch)
        if state_patch:
            state = config.get(ENGINE_STATE_KEY)
            merged = dict(state) if isinstance(state, dict) else {}
            merged.update(state_patch)
            config[ENGINE_STATE_KEY] = merged
        run.config = config
        metrics_summary = patch.get("metrics_summary")
        if isinstance(metrics_summary, dict):
            run.summary = dict(metrics_summary)
        if touch_heartbeat:
            run.heartbeat_at = datetime.now(UTC)
        await session.flush()

    async def request_cancel(
        self, session: AsyncSession, *, organization_id: UUID, run_id: UUID
    ) -> str | None:
        """Ask a run to stop. Returns the status after the request, None if not found.

        A queued run is cancelled at once (no worker holds it); a running run becomes
        ``cancelling`` and its worker stops between items. A finished run is unchanged."""
        run = await self.get(session, organization_id=organization_id, run_id=run_id)
        if run is None:
            return None
        now = datetime.now(UTC)
        if await self.transition(
            session,
            organization_id=organization_id,
            run_id=run_id,
            from_statuses=[RunStatus.queued.value],
            to_status=RunStatus.cancelled,
            outcome="cancelled",
            mark_completed=True,
        ):
            await self._stamp_cancel(session, organization_id, run_id, now)
            return RunStatus.cancelled.value
        if await self.transition(
            session,
            organization_id=organization_id,
            run_id=run_id,
            from_statuses=[RunStatus.running.value],
            to_status=RunStatus.cancelling,
        ):
            await self._stamp_cancel(session, organization_id, run_id, now)
            return RunStatus.cancelling.value
        await session.refresh(run)
        return run.status

    async def _stamp_cancel(
        self, session: AsyncSession, organization_id: UUID, run_id: UUID, now: datetime
    ) -> None:
        await session.execute(
            update(EvaluationRun)
            .where(
                EvaluationRun.id == run_id,
                EvaluationRun.cancel_requested_at.is_(None),
                _in_org(organization_id),
            )
            .values(cancel_requested_at=now)
            .execution_options(synchronize_session=False)
        )

    async def count_active_for_org(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        exclude_run_id: UUID,
        seen_after: datetime,
    ) -> int:
        """Runs of the organization in ``running`` or ``cancelling`` that showed a sign of
        life after ``seen_after`` (heartbeat, else start, else last update). A run of the
        single task engine never heartbeats, and one that died must not block the
        organization for ever."""
        last_seen = func.coalesce(
            EvaluationRun.heartbeat_at, EvaluationRun.started_at, EvaluationRun.updated_at
        )
        return int(
            (
                await session.execute(
                    select(func.count(EvaluationRun.id)).where(
                        EvaluationRun.status.in_(_ACTIVE),
                        EvaluationRun.id != exclude_run_id,
                        last_seen >= seen_after,
                        _in_org(organization_id),
                    )
                )
            ).scalar_one()
        )

    async def list_stale(
        self, session: AsyncSession, *, before: datetime, limit: int
    ) -> list[EvaluationRun]:
        """Open runs without a sign of life since ``before`` (all organizations: only for a
        maintenance session). The heartbeat counts, else the last update."""
        last_seen = func.coalesce(EvaluationRun.heartbeat_at, EvaluationRun.updated_at)
        rows = (
            await session.execute(
                select(EvaluationRun)
                .where(EvaluationRun.status.in_(_OPEN), last_seen < before)
                .order_by(last_seen)
                .limit(limit)
            )
        ).scalars()
        return list(rows.all())


def run_engine_of(run: EvaluationRun) -> str | None:
    config = run.config if isinstance(run.config, dict) else {}
    value = config.get(ENGINE_KEY)
    return value if isinstance(value, str) else None


def engine_state_of(run: EvaluationRun) -> dict[str, Any]:
    config = run.config if isinstance(run.config, dict) else {}
    state = config.get(ENGINE_STATE_KEY)
    return dict(state) if isinstance(state, dict) else {}


def _rowcount(result: Any) -> int:
    return int(cast(CursorResult[Any], result).rowcount or 0)
