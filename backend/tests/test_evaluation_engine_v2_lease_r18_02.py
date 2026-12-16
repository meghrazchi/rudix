"""Run engine v2 (R18-02): run lease, submitter, per-item stops, recovery of deferred runs."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
)
from app.domains.evaluations.repositories.run_lease import (
    RunLeaseRepository,
    lease_is_live,
    lease_owner,
)
from app.models.evaluation import EvaluationRun, EvaluationRunItem
from app.workers import evaluation_tasks
from app.workers.evaluation.config import resolve_comparison_targets
from app.workers.evaluation.engine import entry, plan
from app.workers.evaluation.engine import lease as lease_module
from app.workers.evaluation.engine.lease import Lease, LeaseLostError, hold_lease
from app.workers.evaluation.engine.recovery import recover_stuck_runs
from app.workers.evaluation.run import _load_context
from app.workers.evaluation.summary import assemble_metrics_summary
from tests.evaluation_engine_support import Env, add_launcher, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()
_leases = RunLeaseRepository()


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


async def _drive(run_id: str, user_id: str | None = None, request_id: str | None = None) -> Any:
    return await entry.drive(run_id, request_id=request_id, organization_id=None, user_id=user_id)


# --- lease ------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_lease_states_and_compare_and_set(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    rid = UUID(run_id)
    session = env.session
    assert await _leases.acquire(
        session, organization_id=org_id, run_id=rid, owner="a", ttl_seconds=60
    )
    assert not await _leases.acquire(
        session, organization_id=org_id, run_id=rid, owner="b", ttl_seconds=60
    )
    assert await _leases.acquire(
        session, organization_id=org_id, run_id=rid, owner="a", ttl_seconds=60
    )
    assert not await _leases.release(session, organization_id=org_id, run_id=rid, owner="b")
    state = engine_state_of(await _row(session, run_id))
    assert lease_owner(state) == "a" and lease_is_live(state)
    assert await _leases.release(session, organization_id=org_id, run_id=rid, owner="a")
    assert await _leases.acquire(
        session, organization_id=org_id, run_id=rid, owner="b", ttl_seconds=1
    )
    # An expired lease can be taken over, and the old owner cannot renew or release it.
    later = datetime.now(UTC) + timedelta(seconds=5)
    assert not lease_is_live(engine_state_of(await _row(session, run_id)), now=later)
    run = await _row(session, run_id)
    state = dict(run.config["engine_state"])
    state["lease"] = {
        "owner": "b",
        "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat(),
    }
    run.config = {**run.config, "engine_state": state}
    await session.commit()
    assert await _leases.acquire(
        session, organization_id=org_id, run_id=rid, owner="c", ttl_seconds=60
    )
    assert not await _leases.acquire(
        session, organization_id=org_id, run_id=rid, owner="b", ttl_seconds=60
    )
    # A missing run and another tenant never hold a lease.
    assert not await _leases.acquire(
        session, organization_id=org_id, run_id=uuid4(), owner="a", ttl_seconds=60
    )
    assert not await _leases.acquire(
        session, organization_id=uuid4(), run_id=rid, owner="a", ttl_seconds=60
    )


def test_lease_helpers_read_defensively() -> None:
    assert lease_owner({}) is None and lease_owner({"lease": "x"}) is None
    assert not lease_is_live({}) and not lease_is_live({"lease": {"expires_at": 5}})
    assert not lease_is_live({"lease": {"expires_at": "not a date"}})
    naive = (datetime.now(UTC) + timedelta(hours=1)).replace(tzinfo=None).isoformat()
    assert lease_is_live({"lease": {"expires_at": naive}})


class _Ticker:
    """Drives the keeper one renewal at a time: it waits in ``sleep`` until ``step``."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, fail_on: set[int] | None = None) -> None:
        self.gate: asyncio.Queue[int] = asyncio.Queue()
        self.done = asyncio.Event()
        self.calls = 0
        self.fail_on = fail_on or set()
        real_take = lease_module._take

        async def take(lease: Lease) -> bool:
            if lease.acquired:  # the first call is the acquire of hold_lease
                self.calls += 1
            try:
                if self.calls in self.fail_on and lease.acquired:
                    raise RuntimeError("db blip")
                return await real_take(lease)
            finally:
                if lease.acquired:
                    self.done.set()

        async def sleep(_: float) -> None:
            await self.gate.get()

        monkeypatch.setattr(lease_module, "_take", take)
        monkeypatch.setattr(lease_module, "_sleep", sleep)

    async def step(self) -> None:
        self.done.clear()
        self.gate.put_nowait(1)
        await asyncio.wait_for(self.done.wait(), timeout=10)
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_hold_lease_renews_in_the_background_and_detects_a_takeover(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    ticker = _Ticker(monkeypatch)
    real_sleep = asyncio.sleep
    async with hold_lease(organization_id=org_id, run_id=UUID(run_id)) as held:
        assert held.acquired
        await ticker.step()
        await ticker.step()
        held.check()
        # Someone else takes the lease: the next renewal notices.
        run = await _row(env.session, run_id)
        state = dict(run.config["engine_state"])
        expires = datetime.now(UTC) + timedelta(hours=1)
        state["lease"] = {"owner": "other", "expires_at": expires.isoformat()}
        run.config = {**run.config, "engine_state": state}
        await env.session.commit()
        await ticker.step()
        for _ in range(50):
            if held.lost:
                break
            await real_sleep(0.01)
        assert held.lost
        with pytest.raises(LeaseLostError):
            held.check()
    # A lost lease is not released by the loser.
    assert lease_owner(engine_state_of(await _row(env.session, run_id))) == "other"


@pytest.mark.asyncio
async def test_a_failing_renewal_is_retried(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    ticker = _Ticker(monkeypatch, fail_on={1})
    async with hold_lease(organization_id=org_id, run_id=UUID(run_id)) as held:
        await ticker.step()  # raises inside the keeper, which carries on
        await ticker.step()
        assert not held.lost
        assert lease_owner(engine_state_of(await _row(env.session, run_id))) == held.owner


@pytest.mark.asyncio
async def test_hold_lease_does_not_start_a_keeper_without_the_lease(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    assert await _leases.acquire(
        env.session, organization_id=org_id, run_id=UUID(run_id), owner="x", ttl_seconds=300
    )
    await env.session.commit()
    async with hold_lease(organization_id=org_id, run_id=UUID(run_id)) as held:
        assert not held.acquired
    assert lease_owner(engine_state_of(await _row(env.session, run_id))) == "x"


@pytest.mark.asyncio
async def test_a_lost_lease_ends_the_delivery_quietly(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)

    async def lost(*_: Any, **__: Any) -> Any:
        raise LeaseLostError("taken")

    monkeypatch.setattr(entry, "_drive_with_lease", lost)
    assert (await _drive(run_id))["status"] == "busy"
    # The holder carries the run on; this delivery only comes back, once, after the lease.
    assert len(env.enqueued) == 1
    assert env.enqueued[0]["countdown"] == 1


# --- submitter --------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_submitter_is_stored_and_reused_by_later_deliveries(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    user = await add_launcher(db_session, org_id)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    await _drive(run_id, user_id=user, request_id="req-1")
    state = engine_state_of(await _row(env.session, run_id))
    assert (state["user_id"], state["request_id"]) == (user, "req-1")
    assert [e["user_id"] for e in env.enqueued] == [user]
    assert await entry._submitter(UUID(run_id), None, None) == (user, "req-1")
    assert await entry._submitter(UUID(run_id), "explicit", "r2") == ("explicit", "r2")
    assert await entry._submitter(uuid4(), None, None) == (None, None)


@pytest.mark.asyncio
async def test_a_chat_pipeline_run_without_a_user_fails_instead_of_running_elevated(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch, config={"pipeline": "chat"})
    result = await _drive(run_id)
    assert result["status"] == "failed"
    run = await _row(env.session, run_id)
    assert run.error_code == "principal_missing"
    assert sum(env.retrieval.calls.values()) == 0


# --- per-item stops ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_budget_is_checked_after_every_item_not_every_batch(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch, ["q1", "q2", "q3", "q4"])
    monkeypatch.setattr(settings, "evaluation_batch_size", 4)
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", 50)  # one item is 54 tokens
    result = await _drive(run_id)
    assert result["outcome"] == "budget_exceeded"
    statuses = sorted(
        r.status for r in (await env.session.execute(select(EvaluationRunItem))).scalars()
    )
    assert statuses == ["scored", "skipped", "skipped", "skipped"]


@pytest.mark.asyncio
async def test_error_rate_is_checked_after_every_item(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch, ["q1", "q2", "q3", "q4"])
    monkeypatch.setattr(settings, "evaluation_batch_size", 4)
    for question in ("q1", "q2", "q3", "q4"):
        env.retrieval.script[question] = [ValueError("x")]
    result = await _drive(run_id)
    assert result["outcome"] == "failed"
    assert sum(env.retrieval.calls.values()) == 1


# --- planning races ---------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_concurrent_plan_is_treated_as_planned(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _ = await _setup(db_session, monkeypatch)
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )

    async def clash(*_: Any, **__: Any) -> int:
        raise IntegrityError("insert", {}, Exception("uq_evaluation_run_items_slot"))

    monkeypatch.setattr(plan._items, "create_missing", clash)
    result = await plan.plan_run(ctx, resolve_comparison_targets(ctx.run_config))
    assert result.created == 0 and result.items_total == 3


# --- recovery ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recovery_respects_a_live_lease_and_reuses_the_submitter(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    run = await _row(env.session, run_id)
    old = datetime.now(UTC) - timedelta(hours=2)
    live = {"owner": "w", "expires_at": (datetime.now(UTC) + timedelta(minutes=5)).isoformat()}
    state = {"user_id": "u-1", "request_id": "r-1", "lease": live}
    run.config = {**run.config, "engine_state": state}
    run.status = "running"
    run.heartbeat_at = old
    await env.session.commit()
    factory = evaluation_tasks.SessionLocal
    assert await recover_stuck_runs(session_factory=factory) == {"requeued": 0, "failed": 0}
    state["lease"] = {**live, "expires_at": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()}
    run = await _row(env.session, run_id)
    run.config = {**run.config, "engine_state": state}
    await env.session.commit()
    assert await recover_stuck_runs(session_factory=factory) == {"requeued": 1, "failed": 0}
    assert env.enqueued[-1]["user_id"] == "u-1" and env.enqueued[-1]["request_id"] == "r-1"
    assert org_id is not None


@pytest.mark.asyncio
async def test_a_deferred_queued_run_is_not_stuck_and_keeps_one_chain(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    other = await _other_running_run(env.session, org_id)
    monkeypatch.setattr(settings, "evaluation_max_concurrent_runs_per_org", 1)
    monkeypatch.setattr(settings, "evaluation_stuck_run_threshold_seconds", 60)
    first = await _drive(run_id)
    assert first["deferred"] is True
    assert (await _row(env.session, run_id)).heartbeat_at is not None
    # Passes of the recovery task leave a run that keeps deferring alone, however often.
    for _ in range(5):
        assert await recover_stuck_runs(session_factory=evaluation_tasks.SessionLocal) == {
            "requeued": 0,
            "failed": 0,
        }
    assert len(env.enqueued) == 1
    # Once the blocker is gone the chain starts the run; a duplicate delivery just ends.
    await env.session.execute(
        update(EvaluationRun).where(EvaluationRun.id == UUID(other)).values(status="completed")
    )
    await env.session.commit()
    assert (await _drive(run_id))["status"] == "completed"
    assert (await _drive(run_id))["status"] == "skipped"


async def _other_running_run(session: AsyncSession, org_id: UUID) -> str:
    from app.domains.evaluations.repositories.evaluations import EvaluationRepository

    repo = EvaluationRepository()
    evaluation_set = await repo.create_evaluation_set(session, organization_id=org_id, name="B")
    run = await repo.create_evaluation_run(
        session, evaluation_set_id=evaluation_set.id, config={}, organization_id=org_id
    )
    run.status = "running"
    run.started_at = datetime.now(UTC)
    await session.commit()
    return str(run.id)


@pytest.mark.asyncio
async def test_an_old_run_of_the_single_task_engine_does_not_block_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    other = await _other_running_run(env.session, org_id)
    await env.session.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == UUID(other))
        .values(started_at=datetime.now(UTC) - timedelta(days=2))
    )
    await env.session.commit()
    monkeypatch.setattr(settings, "evaluation_max_concurrent_runs_per_org", 1)
    assert (await _drive(run_id))["status"] == "completed"


@pytest.mark.asyncio
async def test_recovery_failure_removes_the_eval_index(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_evaluation_engine_v2_targets_r18_02 import _targets, _wire_corpus

    env, run_id, _ = await _setup(
        db_session, monkeypatch, ["q1"], {"comparison_targets": _targets()}
    )
    cleanups = _wire_corpus(monkeypatch)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    # A first slice with no time: plans and prepares nothing; prepare runs on the next one.
    await _drive(run_id)
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 600)
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    ticks = iter([0.0, 0.0] + [10_000.0] * 50)
    monkeypatch.setattr("app.workers.evaluation.engine.work.monotonic", lambda: next(ticks))
    await _drive(run_id)  # prepares target 0, no time left for items
    assert cleanups == []
    run = await _row(env.session, run_id)
    state = dict(run.config["engine_state"])
    state["recoveries"] = settings.evaluation_stuck_run_max_recoveries
    run.config = {**run.config, "engine_state": state}
    run.status = "running"
    run.heartbeat_at = datetime.now(UTC) - timedelta(hours=2)
    await env.session.commit()
    counts = await recover_stuck_runs(session_factory=evaluation_tasks.SessionLocal)
    assert counts["failed"] == 1
    assert cleanups == [f"eval-{UUID(run_id).hex[:10]}-1"]


# --- finish by terminal failure and summary ----------------------------------------------


def test_terminal_failure_does_not_flip_a_finished_v2_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers.evaluation import tasks
    from app.workers.evaluation.engine import entry as entry_module

    flips: list[Any] = []
    monkeypatch.setattr(evaluation_tasks, "set_evaluation_status", lambda *a, **k: flips.append(a))
    monkeypatch.setattr(evaluation_tasks, "_record_worker_audit", lambda **_: None)

    async def v2(_: str) -> bool:
        return True

    monkeypatch.setattr(entry_module, "mark_terminal_failure", v2)
    task = tasks.EvaluationTask()
    task.on_terminal_failure(exc=RuntimeError("x"), args=("r",), kwargs={})
    assert flips == []

    async def v1(_: str) -> bool:
        return False

    monkeypatch.setattr(entry_module, "mark_terminal_failure", v1)
    task.on_terminal_failure(exc=RuntimeError("x"), args=("r",), kwargs={})
    assert len(flips) == 1


@pytest.mark.asyncio
async def test_terminal_failure_leaves_a_completed_run_alone(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    assert (await _drive(run_id))["status"] == "completed"
    assert await entry.mark_terminal_failure(run_id) is True
    run = await _row(env.session, run_id)
    assert (run.status, run.outcome) == ("completed", "passed")


@pytest.mark.asyncio
async def test_summary_carries_the_prompt_template(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    ctx.prompt_template_metadata = {"version_id": "v"}
    summary = assemble_metrics_summary(
        ctx, documents_by_id={}, target_summaries=[], per_target_question_scores={}
    )
    assert summary["prompt_template"] == {"version_id": "v"}
    assert env.enqueued == []
