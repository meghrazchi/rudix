"""Run engine v2 (R18-02): races and defensive branches of the engine modules."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.ai.providers.errors import ProviderTimeoutError
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.domains.evaluations.repositories.run_items import ItemSpec, RunItemRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import (
    EvaluationDatasetVersion,
    EvaluationQuestion,
    EvaluationRun,
    EvaluationRunItem,
)
from app.workers import evaluation_tasks
from app.workers.base_task import PermanentTaskError, TransientTaskError
from app.workers.evaluation.config import resolve_comparison_targets
from app.workers.evaluation.engine import entry, finalize, indexes, plan, work
from app.workers.evaluation.engine import item as item_module
from app.workers.evaluation.engine.lease import Lease, LeaseLostError
from app.workers.evaluation.engine.stops import StopReason
from app.workers.evaluation.run import _load_context
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()
_items = RunItemRepository()


async def _env(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, questions: list[str] | None = None
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(db_session, questions or ["q1", "q2"])
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    run = await db_session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    run.config = {**run.config, "run_engine": "v2"}
    await db_session.commit()
    return env, run_id, org_id


async def _ctx(run_id: str) -> Any:
    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    return ctx


async def _drive(run_id: str) -> dict[str, Any]:
    return await entry.drive(run_id, request_id=None, organization_id=None, user_id=None)


@pytest.mark.asyncio
async def test_plan_pins_the_latest_dataset_version(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)
    run = await db_session.get(EvaluationRun, UUID(run_id))
    assert run is not None
    for number in (1, 2):
        db_session.add(
            EvaluationDatasetVersion(
                evaluation_set_id=run.evaluation_set_id,
                version_number=number,
                question_count=2,
                snapshot={},
            )
        )
    await db_session.commit()
    ctx = await _ctx(run_id)
    result = await plan.plan_run(ctx, resolve_comparison_targets(ctx.run_config))
    assert result.items_total == 2 and result.created == 2
    await db_session.refresh(run)
    pinned = run.config["engine_state"]["pinned"]
    assert pinned["dataset_version_number"] == 2 and pinned["matches_version"] is True
    assert str(run.dataset_version_id) == pinned["dataset_version_id"]


@pytest.mark.asyncio
async def test_plan_of_a_missing_run_is_permanent(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    ctx.parsed_run_id = uuid4()
    with pytest.raises(PermanentTaskError, match="not found"):
        await plan.plan_run(ctx, [])


@pytest.mark.asyncio
async def test_drive_reports_a_run_that_vanished(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)

    async def gone(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(entry._control, "get", gone)
    with pytest.raises(PermanentTaskError, match="not found"):
        await _drive(run_id)


@pytest.mark.asyncio
async def test_drive_skips_when_another_delivery_started_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)

    async def lost(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(entry._control, "transition", lost)
    assert (await _drive(run_id))["status"] == "skipped"


@pytest.mark.asyncio
async def test_busy_setting_overrides_retry_the_delivery(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.evaluations.services.setting_overrides import SettingOverridesBusyError

    _e, run_id, _ = await _env(db_session, monkeypatch)

    def busy(_: Any) -> Any:
        raise SettingOverridesBusyError("busy")

    monkeypatch.setattr(entry, "apply_setting_overrides", busy)
    with pytest.raises(TransientTaskError, match="will retry"):
        await _drive(run_id)


@pytest.mark.asyncio
async def test_cancelled_run_prepares_nothing_and_finalizes(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _env(db_session, monkeypatch)
    await db_session.execute(
        update(EvaluationRun).where(EvaluationRun.id == UUID(run_id)).values(status="running")
    )
    await db_session.commit()
    await _control.request_cancel(db_session, organization_id=org_id, run_id=UUID(run_id))
    await db_session.commit()
    result = await _drive(run_id)
    assert result["status"] == "cancelled"
    assert sum(env.retrieval.calls.values()) == 0


def test_drive_sync_runs_the_coroutine_on_the_worker_loop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def fake(run_id: str, **_: Any) -> dict[str, Any]:
        return {"evaluation_run_id": run_id}

    monkeypatch.setattr(entry, "drive", fake)
    out = entry.drive_sync("r", request_id=None, organization_id=None, user_id=None)
    assert out == {"evaluation_run_id": "r"}


@pytest.mark.asyncio
async def test_terminal_failure_needs_the_dataset(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)

    async def none(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(evaluation_tasks._evaluation_repository, "get_evaluation_set_by_id", none)
    assert await entry.mark_terminal_failure(run_id) is False


@pytest.mark.asyncio
async def test_finalize_waits_for_open_items_and_ignores_unknown_runs(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _org_id = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    targets = resolve_comparison_targets(ctx.run_config)
    await plan.plan_run(ctx, targets)
    assert await finalize.finalize_run(ctx, {}, targets) is None  # items pending
    ctx.parsed_run_id = uuid4()
    assert await finalize.finalize_run(ctx, {}, targets) is None  # no such run


@pytest.mark.asyncio
async def test_finalize_of_a_cancelling_run_without_a_recorded_reason(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, org_id = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    targets = resolve_comparison_targets(ctx.run_config)
    await plan.plan_run(ctx, targets)
    await _items.skip_pending(db_session, organization_id=org_id, run_id=UUID(run_id))
    await db_session.execute(
        update(EvaluationRun).where(EvaluationRun.id == UUID(run_id)).values(status="cancelling")
    )
    await db_session.commit()
    result = await finalize.finalize_run(ctx, {}, targets)
    assert result is not None and result["status"] == "cancelled"
    assert result["finalized"] is True
    # A second finalize loses the transition and reports it.
    again = await finalize.finalize_run(ctx, {}, targets)
    assert again is not None and again["finalized"] is False


@pytest.mark.asyncio
async def test_target_state_of_a_missing_run_is_ignored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    await indexes.record_target(ctx.owner_organization_id, uuid4(), "0", {"x": 1})
    assert await indexes.read_state(ctx.owner_organization_id, uuid4()) == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [asyncio.CancelledError, LeaseLostError])
async def test_cancelled_or_lost_batch_propagates_without_touching_items(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, error: type[BaseException]
) -> None:
    _e, run_id, _org_id = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)

    async def raises(*_: Any, **__: Any) -> bool:
        raise error

    monkeypatch.setattr(work, "_run_one", raises)
    runtime = item_module.TargetRuntime(
        target=resolve_comparison_targets(ctx.run_config)[0],
        index_version="v1",
        retrieval_service=None,
        offload_blocking=False,
    )
    lease = Lease(ctx.owner_organization_id, ctx.parsed_run_id, "me", acquired=True)
    with pytest.raises(error):
        await work._run_batch(ctx, runtime, [_fake_claimed()], {}, lease)


def _fake_claimed() -> Any:
    from app.domains.evaluations.repositories.run_items import ClaimedItem

    return ClaimedItem(uuid4(), uuid4(), "h", 0, 0, 1)


async def _claimed_item(
    env: Env, run_id: str, org_id: UUID, question_text: str = "q1"
) -> tuple[Any, EvaluationQuestion]:
    question = (
        await env.session.execute(
            select(EvaluationQuestion).where(EvaluationQuestion.question == question_text)
        )
    ).scalar_one()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(question.id, plan.question_hash(question), 0)],
    )
    (claimed,) = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=1
    )
    await env.session.commit()
    return claimed, question


def _runtime(env: Env, ctx: Any) -> item_module.TargetRuntime:
    return item_module.TargetRuntime(
        target=resolve_comparison_targets(ctx.run_config)[0],
        index_version="v1",
        retrieval_service=env.retrieval,
        offload_blocking=False,
    )


@pytest.mark.asyncio
async def test_item_whose_question_was_deleted_is_errored(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    claimed, _question = await _claimed_item(env, run_id, org_id)
    outcome = await item_module.execute_item(ctx, _runtime(env, ctx), claimed, None)
    assert (outcome.scored, outcome.error_code) == (False, "question_changed")
    row = (await env.session.execute(select(EvaluationRunItem))).scalars().first()
    assert row is not None
    await env.session.refresh(row)
    assert row.status == "errored"


@pytest.mark.asyncio
async def test_retry_stops_when_the_item_was_taken_away_during_the_backoff(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    claimed, question = await _claimed_item(env, run_id, org_id)
    env.retrieval.script["q1"] = [ProviderTimeoutError("t")] * 3

    async def taken_away(_: float) -> None:
        await _items.release_running(
            env.session, organization_id=org_id, run_id=UUID(run_id), max_attempts=99
        )
        await env.session.commit()

    monkeypatch.setattr(item_module.asyncio, "sleep", taken_away)
    with pytest.raises(ProviderTimeoutError):
        await item_module.execute_item(ctx, _runtime(env, ctx), claimed, question)


@pytest.mark.asyncio
async def test_a_failed_commit_rolls_back_and_raises(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _env(db_session, monkeypatch)
    ctx = await _ctx(run_id)
    claimed, question = await _claimed_item(env, run_id, org_id)

    async def broken(*_: Any, **__: Any) -> bool:
        raise RuntimeError("db down")

    monkeypatch.setattr(item_module._items, "finish", broken)
    with pytest.raises(RuntimeError, match="db down"):
        await item_module.execute_item(ctx, _runtime(env, ctx), claimed, question)
    row = (await env.session.execute(select(EvaluationRunItem))).scalars().first()
    assert row is not None
    await env.session.refresh(row)
    assert row.status == ItemStatus.running.value  # the batch requeues it


def test_stop_reasons_are_the_stored_codes() -> None:
    assert StopReason.budget.value == "budget_exceeded"
    assert StopReason.error_rate.value == "error_rate_exceeded"


@pytest.mark.asyncio
async def test_a_run_with_items_still_open_elsewhere_reports_waiting(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _e, run_id, _ = await _env(db_session, monkeypatch)

    async def _still_open(*_a: Any, **_k: Any) -> None:
        return None

    monkeypatch.setattr(entry, "finalize_run", _still_open)
    result = await _drive(run_id)
    assert result["status"] == "running"
    assert result["waiting"] is True
