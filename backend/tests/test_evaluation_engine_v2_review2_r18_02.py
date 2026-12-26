"""Run engine v2: second review fixes (lease hand-over, busy comes back, claim tokens)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.settings.evaluation_runs import validate_evaluation_lease
from app.domains.evaluations.repositories.run_control import RunControlRepository, engine_state_of
from app.domains.evaluations.repositories.run_items import ItemSpec, RunItemRepository
from app.models.evaluation import EvaluationQuestion, EvaluationRun, EvaluationRunItem
from app.workers import evaluation_tasks
from app.workers.base_task import TransientTaskError
from app.workers.evaluation.config import resolve_comparison_targets
from app.workers.evaluation.engine import entry, indexes, plan, recovery, work
from app.workers.evaluation.engine import lease as lease_module
from app.workers.evaluation.engine.item import TargetRuntime
from app.workers.evaluation.engine.lease import Lease, LeaseLostError
from app.workers.evaluation.run import _load_context
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()
_items = RunItemRepository()


async def _setup(
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    questions: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(
        db_session, questions or ["q1", "q2", "q3"], config={"run_engine": "v2", **(config or {})}
    )
    return make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id), run_id, org_id


async def _row(session: AsyncSession, run_id: str) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _drive(run_id: str) -> Any:
    return await entry.drive(run_id, request_id=None, organization_id=None, user_id=None)


async def _set_state(env: Env, run_id: str, **state: Any) -> None:
    run = await _row(env.session, run_id)
    merged = {**dict(run.config.get("engine_state") or {}), **state}
    run.config = {**run.config, "engine_state": merged}
    await env.session.commit()


def _live_lease(seconds: float) -> dict[str, str]:
    expires = datetime.now(UTC) + timedelta(seconds=seconds)
    return {"owner": "other", "expires_at": expires.isoformat()}


# --- H1: the lease is free when the next slice is enqueued ---------------------------------


@pytest.mark.asyncio
async def test_the_lease_is_released_before_the_next_slice_is_enqueued(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    ticks = iter([0.0, 0.0] + [10_000.0] * 50)
    monkeypatch.setattr("app.workers.evaluation.engine.work.monotonic", lambda: next(ticks))
    seen: list[dict[str, Any]] = []
    real = entry.enqueue_run

    async def spy(*args: Any, **kwargs: Any) -> None:
        seen.append(engine_state_of(await _row(env.session, run_id)))
        await real(*args, **kwargs)

    monkeypatch.setattr(entry, "enqueue_run", spy)
    result = await _drive(run_id)
    assert result["continued"] is True
    assert len(seen) == 1 and "lease" not in seen[0]


# --- H1 / H2: a delivery that finds the lease held comes back ------------------------------


@pytest.mark.asyncio
async def test_a_busy_delivery_comes_back_when_the_lease_would_expire(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    await _set_state(env, run_id, lease=_live_lease(40))
    result = await _drive(run_id)
    assert result["status"] == "busy"
    assert len(env.enqueued) == 1
    assert 40 <= env.enqueued[0]["countdown"] <= 43
    assert sum(env.retrieval.calls.values()) == 0


@pytest.mark.asyncio
async def test_a_busy_delivery_of_a_finished_run_does_not_come_back(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    assert (await _drive(run_id))["status"] == "completed"
    await _set_state(env, run_id, lease=_live_lease(40))
    enqueued = len(env.enqueued)
    await _drive(run_id)
    assert len(env.enqueued) == enqueued


@pytest.mark.asyncio
async def test_progress_resets_the_recovery_counter(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    await _set_state(env, run_id, recoveries=2)
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    ticks = iter([0.0, 0.0] + [10_000.0] * 50)
    monkeypatch.setattr("app.workers.evaluation.engine.work.monotonic", lambda: next(ticks))
    await _drive(run_id)
    assert engine_state_of(await _row(env.session, run_id))["recoveries"] == 0


# --- M1: items another delivery owns are never put back -------------------------------------


async def _batch(env: Env, run_id: str, org_id: UUID) -> tuple[Any, Any, list[Any], Any]:
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    questions = (await env.session.execute(select(EvaluationQuestion))).scalars().all()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(q.id, plan.question_hash(q), 0) for q in questions[:2]],
    )
    claimed = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=2
    )
    await env.session.commit()
    runtime = TargetRuntime(
        target=SimpleNamespace(),  # type: ignore[arg-type]
        index_version="v1",
        retrieval_service=env.retrieval,
        offload_blocking=True,
    )
    return ctx, runtime, claimed, {q.id: q for q in questions}


async def _statuses(env: Env) -> dict[Any, str]:
    rows = (await env.session.execute(select(EvaluationRunItem))).scalars().all()
    for row in rows:
        await env.session.refresh(row)
    return {row.id: row.status for row in rows}


@pytest.mark.asyncio
async def test_an_infrastructure_failure_does_not_requeue_items_taken_by_another_delivery(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    ctx, runtime, claimed, questions = await _batch(env, run_id, org_id)
    lease = Lease(org_id, UUID(run_id), "me", acquired=True)

    async def broken(_ctx: Any, _rt: Any, item: Any, _q: Any) -> None:
        if item.id == claimed[0].id:  # another delivery re-claimed this one meanwhile
            await env.session.execute(
                update(EvaluationRunItem)
                .where(EvaluationRunItem.id == item.id)
                .values(attempt=item.attempt + 1)
            )
            await env.session.commit()
        raise RuntimeError("db down")

    monkeypatch.setattr(work, "execute_item", broken)
    with pytest.raises(TransientTaskError):
        await work._run_batch(ctx, runtime, claimed, questions, lease)
    statuses = await _statuses(env)
    assert statuses[claimed[0].id] == "running"  # the new holder's, untouched
    assert statuses[claimed[1].id] == "pending"


@pytest.mark.asyncio
async def test_a_lost_lease_beats_the_infrastructure_branch(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    ctx, runtime, claimed, questions = await _batch(env, run_id, org_id)
    lease = Lease(org_id, UUID(run_id), "me", acquired=True)

    async def broken(*_a: Any) -> None:
        lease.lost = True
        raise RuntimeError("db down")

    monkeypatch.setattr(work, "execute_item", broken)
    with pytest.raises(LeaseLostError):
        await work._run_batch(ctx, runtime, claimed, questions, lease)
    assert set((await _statuses(env)).values()) == {"running"}


# --- M2: blocking work is off the loop, a lost lease is noticed after preparation -----------


@pytest.mark.asyncio
async def test_items_always_run_with_blocking_calls_off_the_event_loop(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _ = await _setup(db_session, monkeypatch, ["q1"])
    assert settings.evaluation_run_max_concurrent_items == 1
    seen: list[bool] = []
    real = work.execute_item

    async def spy(ctx: Any, runtime: Any, *rest: Any) -> Any:
        seen.append(runtime.offload_blocking)
        return await real(ctx, runtime, *rest)

    monkeypatch.setattr(work, "execute_item", spy)
    assert (await _drive(run_id))["status"] == "completed"
    assert seen == [True]


@pytest.mark.asyncio
async def test_a_delivery_that_lost_the_lease_during_preparation_stops_and_keeps_the_index(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_evaluation_engine_v2_targets_r18_02 import _targets, _wire_corpus

    _env, run_id, org_id = await _setup(
        db_session, monkeypatch, ["q1"], {"comparison_targets": _targets()}
    )
    cleanups = _wire_corpus(monkeypatch)
    real = evaluation_tasks._prepare_chunking_target_corpus_async
    lease = Lease(org_id, UUID(run_id), "me", acquired=True)

    async def slow(**kwargs: Any) -> Any:
        out = await real(**kwargs)
        lease.lost = True  # the keeper noticed a takeover during the long call
        return out

    monkeypatch.setattr(evaluation_tasks, "_prepare_chunking_target_corpus_async", slow)
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    target = resolve_comparison_targets(ctx.run_config)[0]
    with pytest.raises(LeaseLostError):
        await work._prepare_target(ctx, 0, target, lease)
    assert cleanups == []

    async def failing(**_: Any) -> Any:
        lease.lost = True
        raise RuntimeError("re-ingest failed")

    monkeypatch.setattr(evaluation_tasks, "_prepare_chunking_target_corpus_async", failing)
    with pytest.raises(RuntimeError):
        await work._prepare_target(ctx, 0, target, lease)
    assert cleanups == []


def test_the_lease_must_outlast_a_blocking_call() -> None:
    validate_evaluation_lease(
        SimpleNamespace(evaluation_run_lease_seconds=120, request_timeout_seconds=30)
    )
    with pytest.raises(ValueError, match="evaluation_run_lease_seconds"):
        validate_evaluation_lease(
            SimpleNamespace(evaluation_run_lease_seconds=60, request_timeout_seconds=30)
        )


# --- M3: a spent task stops renewing --------------------------------------------------------


@pytest.mark.asyncio
async def test_the_keeper_does_not_swallow_a_soft_time_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def no_sleep(_: float) -> None:
        await asyncio.sleep(0)

    async def spent(_lease: Lease) -> bool:
        raise SoftTimeLimitExceeded()

    monkeypatch.setattr(lease_module, "_sleep", no_sleep)
    monkeypatch.setattr(lease_module, "_take", spent)
    lease = Lease(UUID(int=1), UUID(int=2), "me", acquired=True)
    with pytest.raises(SoftTimeLimitExceeded):
        await lease_module._keep(lease)
    assert lease.lost is True


# --- LOW items ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recovery_looks_again_under_the_lock_before_taking_a_run_over(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    run = await _row(env.session, run_id)
    run.status = "running"
    await env.session.commit()
    await _set_state(env, run_id, lease=_live_lease(300))
    run = await _row(env.session, run_id)
    counts = {"requeued": 0, "failed": 0}
    stale_state: dict[str, Any] = {}  # what the unlocked listing saw: no lease
    await recovery._recover_one(
        env.session, UUID(run_id), run.evaluation_set_id, stale_state, counts
    )
    assert counts == {"requeued": 0, "failed": 0} and env.enqueued == []
    # A run that finished since the listing is left alone as well.
    await _set_state(env, run_id, lease=None)
    run = await _row(env.session, run_id)
    run.status = "completed"
    await env.session.commit()
    await recovery._recover_one(
        env.session, UUID(run_id), run.evaluation_set_id, stale_state, counts
    )
    assert counts == {"requeued": 0, "failed": 0} and env.enqueued == []
    assert org_id is not None


@pytest.mark.asyncio
async def test_a_failed_index_cleanup_stays_open_and_is_retried(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.workers.evaluation_index_cleanup import EvalIndexCleanupResult

    env, run_id, org_id = await _setup(db_session, monkeypatch)
    version = f"eval-{UUID(run_id).hex[:10]}-1"
    await indexes.record_target(org_id, UUID(run_id), "0", {"index_version": version})
    calls: list[str] = []

    async def cleanup(*, index_version: str, document_ids: list[UUID], **_: Any) -> Any:
        calls.append(index_version)
        if len(calls) == 1:
            raise RuntimeError("qdrant down")
        return EvalIndexCleanupResult(index_version, 1, 1, 0, 0)

    monkeypatch.setattr(evaluation_tasks, "cleanup_eval_index_version_async", cleanup)
    first = await indexes.cleanup_run_indexes(org_id, UUID(run_id), user_id=None, request_id=None)
    assert first[0]["error"] == "RuntimeError"
    assert (
        "cleaned" not in engine_state_of(await _row(env.session, run_id))
        or not (engine_state_of(await _row(env.session, run_id))["cleaned"])
    )
    second = await indexes.cleanup_run_indexes(org_id, UUID(run_id), user_id=None, request_id=None)
    assert second and "error" not in second[0]
    assert engine_state_of(await _row(env.session, run_id))["cleaned"] == ["0"]
    assert calls == [version, version]


@pytest.mark.asyncio
async def test_principal_missing_is_decided_inside_the_lease(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch, config={"pipeline": "chat"})
    await _set_state(env, run_id, lease=_live_lease(60))
    result = await _drive(run_id)
    assert result["status"] == "busy"
    assert (await _row(env.session, run_id)).status != "failed"


def test_a_failed_guarded_failure_does_not_fall_back_to_the_unguarded_write(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.workers.evaluation import tasks
    from app.workers.evaluation.engine import entry as entry_module

    flips: list[Any] = []
    monkeypatch.setattr(evaluation_tasks, "set_evaluation_status", lambda *a, **k: flips.append(a))
    monkeypatch.setattr(evaluation_tasks, "_record_worker_audit", lambda **_: None)

    async def broken(_: str) -> bool:
        raise RuntimeError("db down")

    async def stored_v2(_: str) -> bool:
        return True

    async def stored_v1(_: str) -> bool:
        return False

    monkeypatch.setattr(entry_module, "mark_terminal_failure", broken)
    task = tasks.EvaluationTask()
    monkeypatch.setattr(entry_module, "is_v2_run", stored_v2)
    task.on_terminal_failure(exc=RuntimeError("x"), args=("r",), kwargs={})
    assert flips == []
    monkeypatch.setattr(entry_module, "is_v2_run", stored_v1)
    task.on_terminal_failure(exc=RuntimeError("x"), args=("r",), kwargs={})
    assert len(flips) == 1


@pytest.mark.asyncio
async def test_is_v2_run_reads_the_stored_marker(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    assert await entry.is_v2_run(run_id) is True
    run = await _row(env.session, run_id)
    run.config = {k: v for k, v in run.config.items() if k != "run_engine"}
    await env.session.commit()
    assert await entry.is_v2_run(run_id) is False
    assert await entry.is_v2_run(str(UUID(int=7))) is False
