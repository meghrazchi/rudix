"""Run engine v2 (R18-02): engine selection, task wiring, recovery, repositories."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.admin.services.feature_flag_service import FeatureFlagService
from app.domains.evaluations.repositories.evaluations import EvaluationRepository
from app.domains.evaluations.repositories.run_control import (
    RunControlRepository,
    engine_state_of,
    run_engine_of,
)
from app.domains.evaluations.repositories.run_items import (
    ClaimedItem,
    ItemSpec,
    ResultPayload,
    RunItemRepository,
)
from app.models.enums import EvaluationRunStatus as RunStatus
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunItem,
)
from app.workers import evaluation_tasks
from app.workers.base_task import PermanentTaskError
from app.workers.evaluation.engine import notify
from app.workers.evaluation.engine.recovery import (
    maintenance_session_factory,
    recover_stuck_runs,
)
from app.workers.evaluation.engine.selection import select_engine
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()
_items = RunItemRepository()


async def _row(session: AsyncSession, run_id: str | UUID) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(str(run_id))))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _setup(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, questions: list[str] | None = None
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(db_session, questions or ["q1", "q2"])
    return make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id), run_id, org_id


# --- engine selection -------------------------------------------------------------------


@pytest.mark.asyncio
async def test_flag_on_selects_v2_and_records_it(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    assert await select_engine(UUID(run_id)) == "v2"
    assert run_engine_of(await _row(env.session, run_id)) == "v2"
    # The recorded engine wins over a later flag change.
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", False)
    assert await select_engine(UUID(run_id)) == "v2"


@pytest.mark.asyncio
async def test_flag_off_selects_v1_and_records_it(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", False)
    assert await select_engine(UUID(run_id)) == "v1"
    assert run_engine_of(await _row(env.session, run_id)) == "v1"
    monkeypatch.setattr(settings, "feature_enable_evaluation_run_engine_v2", True)
    assert await select_engine(UUID(run_id)) == "v1"


@pytest.mark.asyncio
async def test_org_override_beats_the_environment_default(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    await FeatureFlagService().set_flag(
        env.session,
        organization_id=org_id,
        flag_name="evaluation_run_engine_v2",
        enabled=False,
        reason=None,
        overridden_by_user_id=None,
    )
    await env.session.commit()
    assert await select_engine(UUID(run_id)) == "v1"


@pytest.mark.asyncio
async def test_run_started_before_the_marker_stays_on_the_old_path(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    await env.session.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == UUID(run_id))
        .values(status=RunStatus.running.value)
    )
    await env.session.commit()
    assert await select_engine(UUID(run_id)) == "v1"
    assert run_engine_of(await _row(env.session, run_id)) is None


@pytest.mark.asyncio
async def test_agent_task_datasets_stay_on_the_old_engine(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.domains.evaluations.schemas.agent_task import DATASET_TYPE_AGENT_TASK

    env, run_id, _org_id = await _setup(db_session, monkeypatch)
    run = await _row(env.session, run_id)
    evaluation_set = await EvaluationRepository().get_evaluation_set_by_id(
        env.session, evaluation_set_id=run.evaluation_set_id
    )
    assert evaluation_set is not None
    evaluation_set.scope_json = {"dataset_type": DATASET_TYPE_AGENT_TASK}
    await env.session.commit()
    assert await select_engine(UUID(run_id)) == "v1"


@pytest.mark.asyncio
async def test_selection_of_missing_run_or_set_is_permanent(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    _env, run_id, _ = await _setup(db_session, monkeypatch)
    with pytest.raises(PermanentTaskError, match="run not found"):
        await select_engine(uuid4())
    from app.workers.evaluation.engine import selection

    async def no_set(*_: Any, **__: Any) -> None:
        return None

    monkeypatch.setattr(evaluation_tasks._evaluation_repository, "get_evaluation_set_by_id", no_set)
    with pytest.raises(PermanentTaskError, match="set not found"):
        await selection.select_engine(UUID(run_id))


# --- Celery entry point -----------------------------------------------------------------


def test_task_runs_v1_for_a_flag_off_run_without_touching_the_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.workers.evaluation.engine.selection as selection

    async def v1(_: UUID) -> str:
        return "v1"

    monkeypatch.setattr(selection, "select_engine", v1)
    monkeypatch.setattr(evaluation_tasks, "get_evaluation_status", lambda _: "queued")
    monkeypatch.setattr(evaluation_tasks, "set_evaluation_status", lambda *a, **k: False)
    with pytest.raises(evaluation_tasks.TransientTaskError, match="running state"):
        evaluation_tasks.run_evaluation.run(str(uuid4()))


def test_task_routes_a_v2_run_to_the_engine_and_announces_the_final_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.workers.evaluation.engine.selection as selection
    from app.workers.evaluation.engine import entry

    async def v2(_: UUID) -> str:
        return "v2"

    announced: list[dict[str, Any]] = []
    monkeypatch.setattr(selection, "select_engine", v2)
    monkeypatch.setattr(evaluation_tasks, "get_evaluation_status", lambda _: "queued")
    monkeypatch.setattr(
        entry, "drive_sync", lambda *a, **k: {"finalized": True, "status": "completed"}
    )
    monkeypatch.setattr(notify, "announce_final", lambda result, **k: announced.append(result))
    run_id = str(uuid4())
    result = evaluation_tasks.run_evaluation.run(run_id, organization_id="o", user_id="u")
    assert result["status"] == "completed" and announced == [result]

    announced.clear()
    monkeypatch.setattr(entry, "drive_sync", lambda *a, **k: {"status": "running"})
    assert evaluation_tasks.run_evaluation.run(run_id)["status"] == "running"
    assert announced == []


def test_announce_final_audits_and_notifies(monkeypatch: pytest.MonkeyPatch) -> None:
    audits: list[dict[str, Any]] = []
    notes: list[dict[str, Any]] = []
    monkeypatch.setattr(evaluation_tasks, "_record_worker_audit", lambda **k: audits.append(k))
    monkeypatch.setattr(notify, "emit_notification", lambda **k: notes.append(k))
    base = {"question_total_count": 4, "question_success_count": 3, "question_failure_count": 1}
    for status, outcome, title in [
        ("completed", "passed", "Evaluation run completed"),
        ("cancelled", "cancelled", "Evaluation run cancelled"),
        ("failed", "failed", "Evaluation run failed"),
    ]:
        notify.announce_final(
            {"status": status, "outcome": outcome, **base},
            evaluation_run_id="r",
            organization_id="o",
            user_id="u",
            request_id=None,
        )
        assert notes[-1]["title"] == title
    assert [a["metadata"]["outcome"] for a in audits] == ["passed", "cancelled", "failed"]
    assert notes[0]["message"] == "3/4 question(s) passed."
    assert notes[0]["severity"] == "info" and notes[2]["severity"] == "error"


def test_recover_task_runs_the_recovery_body(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers.evaluation import tasks
    from app.workers.evaluation.engine import recovery

    async def fake() -> dict[str, int]:
        return {"requeued": 1, "failed": 0}

    monkeypatch.setattr(recovery, "recover_stuck_runs", fake)
    assert tasks.recover_evaluation_runs.run() == {"requeued": 1, "failed": 0}


def test_recovery_is_scheduled_and_routed() -> None:
    from app.workers.celery_app import BEAT_SCHEDULE, TASK_ROUTES

    entry = BEAT_SCHEDULE["evaluations-runs-recover"]
    assert entry["task"] == "evaluations.runs.recover"
    assert entry["schedule"] == settings.evaluation_stuck_run_check_interval_seconds
    assert "evaluations.runs.recover" in TASK_ROUTES
    assert TASK_ROUTES["evaluations.run"] == {
        "queue": settings.celery_queue_evaluations,
        "routing_key": settings.celery_queue_evaluations,
    }
    assert isinstance(maintenance_session_factory(), object)


@pytest.mark.asyncio
async def test_enqueue_run_sends_the_entry_point_task(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers.evaluation.engine.dispatch import enqueue_run

    sent: list[dict[str, Any]] = []

    class FakeTask:
        def apply_async(self, **kwargs: Any) -> None:
            sent.append(kwargs)

    monkeypatch.setattr(evaluation_tasks, "run_evaluation", FakeTask())
    await enqueue_run("r", organization_id="o", user_id=None, request_id="x", countdown=5)
    assert sent == [
        {
            "args": ["r"],
            "kwargs": {"organization_id": "o", "user_id": None, "request_id": "x"},
            "countdown": 5,
        }
    ]


# --- stuck-run recovery ------------------------------------------------------------------


async def _stuck_run(
    env: Env, run_id: str, *, age: timedelta, engine: str | None = "v2", state: dict | None = None
) -> None:
    run = await _row(env.session, run_id)
    config = dict(run.config)
    if engine:
        config["run_engine"] = engine
    if state:
        config["engine_state"] = state
    run.config = config
    run.status = "running"
    run.heartbeat_at = datetime.now(UTC) - age
    await env.session.commit()


def _factory(env: Env) -> Any:
    from app.workers import evaluation_tasks as facade

    return facade.SessionLocal


@pytest.mark.asyncio
async def test_recovery_requeues_a_stuck_run_and_releases_its_items(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    await _stuck_run(env, run_id, age=timedelta(hours=1))
    specs = [
        ItemSpec(question_id=q, question_hash="h", target_index=0)
        for q in (await env.session.execute(select(EvaluationQuestion.id))).scalars()
    ]
    await _items.create_missing(
        env.session, organization_id=org_id, run_id=UUID(run_id), specs=specs
    )
    claimed = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=2
    )
    await env.session.commit()
    assert len(claimed) == 2

    counts = await recover_stuck_runs(session_factory=_factory(env))
    assert counts == {"requeued": 1, "failed": 0}
    statuses = {r.status for r in (await env.session.execute(select(EvaluationRunItem))).scalars()}
    assert statuses == {"pending"}
    run = await _row(env.session, run_id)
    assert engine_state_of(run)["recoveries"] == 1
    assert env.enqueued == [
        {"run_id": run_id, "organization_id": str(org_id), "user_id": None, "request_id": None}
    ]
    # The heartbeat restarted, so a second pass leaves the run alone.
    assert await recover_stuck_runs(session_factory=_factory(env)) == {"requeued": 0, "failed": 0}


@pytest.mark.asyncio
async def test_recovery_errors_items_out_of_attempts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    await _stuck_run(env, run_id, age=timedelta(hours=1))
    question_id = (await env.session.execute(select(EvaluationQuestion.id))).scalar_one()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(question_id, "h", 0)],
    )
    for _ in range(settings.evaluation_item_max_attempts):
        await env.session.execute(update(EvaluationRunItem).values(status="pending"))
        await _items.claim_pending(
            env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=1
        )
    await env.session.commit()
    await recover_stuck_runs(session_factory=_factory(env))
    item = (await env.session.execute(select(EvaluationRunItem))).scalar_one()
    await env.session.refresh(item)
    assert (item.status, item.error_code) == ("errored", "worker_lost")


@pytest.mark.asyncio
async def test_recovery_fails_a_run_after_too_many_recoveries(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    await _stuck_run(
        env,
        run_id,
        age=timedelta(hours=1),
        state={"recoveries": settings.evaluation_stuck_run_max_recoveries},
    )
    counts = await recover_stuck_runs(session_factory=_factory(env))
    assert counts == {"requeued": 0, "failed": 1}
    run = await _row(env.session, run_id)
    assert (run.status, run.outcome, run.error_code) == ("failed", "failed", "worker_lost")
    assert env.enqueued == []


@pytest.mark.asyncio
async def test_recovery_skips_old_engine_fresh_and_set_less_runs(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = await _setup(db_session, monkeypatch)
    await _stuck_run(env, run_id, age=timedelta(hours=1), engine=None)
    assert await recover_stuck_runs(session_factory=_factory(env)) == {"requeued": 0, "failed": 0}
    await _stuck_run(env, run_id, age=timedelta(seconds=1))
    assert await recover_stuck_runs(session_factory=_factory(env)) == {"requeued": 0, "failed": 0}
    # A run whose dataset is gone is left alone.
    await _stuck_run(env, run_id, age=timedelta(hours=1))
    from app.workers.evaluation.engine import recovery

    async def gone(*_: Any, **__: Any) -> None:
        return None

    class _Result:
        def scalar_one_or_none(self) -> None:
            return None

    class _Session:
        async def execute(self, *_: Any, **__: Any) -> _Result:
            return _Result()

    counts = {"requeued": 0, "failed": 0}
    await recovery._recover_one(_Session(), UUID(run_id), uuid4(), {}, counts)
    assert counts == {"requeued": 0, "failed": 0}


# --- repositories ------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_claim_and_finish_are_scoped_to_the_organization(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    question_ids = list((await env.session.execute(select(EvaluationQuestion.id))).scalars())
    specs = [ItemSpec(q, "h", 0) for q in question_ids]
    assert (
        await _items.create_missing(
            env.session, organization_id=org_id, run_id=UUID(run_id), specs=specs
        )
        == 2
    )
    assert (
        await _items.create_missing(
            env.session, organization_id=org_id, run_id=UUID(run_id), specs=specs
        )
        == 0
    )
    other_org = uuid4()
    assert (
        await _items.claim_pending(
            env.session, organization_id=other_org, run_id=UUID(run_id), target_index=0, limit=5
        )
        == []
    )
    assert (
        await _items.skip_pending(env.session, organization_id=other_org, run_id=UUID(run_id)) == 0
    )
    assert (
        await _items.status_counts(env.session, organization_id=other_org, run_id=UUID(run_id))
        == {}
    )
    assert (
        await _items.pending_targets(env.session, organization_id=other_org, run_id=UUID(run_id))
        == []
    )
    assert await _items.usage_totals(
        env.session, organization_id=other_org, run_id=UUID(run_id)
    ) == (0, 0, Decimal(0))
    assert (
        await _items.list_for_summary(env.session, organization_id=other_org, run_id=UUID(run_id))
        == []
    )
    mine = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=5
    )
    assert len(mine) == 2 and {m.attempt for m in mine} == {1}
    assert await _items.bump_attempt(env.session, item_id=mine[0].id) == 2
    assert await _items.finish(env.session, item_id=mine[0].id, status=_status("scored")) is True
    assert await _items.finish(env.session, item_id=mine[0].id, status=_status("scored")) is False
    assert await _items.bump_attempt(env.session, item_id=mine[0].id) is None
    assert await _items.requeue(env.session, item_ids=[]) == 0
    assert await _items.requeue(env.session, item_ids=[mine[0].id, mine[1].id]) == 1


def _status(name: str) -> Any:
    from app.models.enums import EvaluationRunItemStatus

    return EvaluationRunItemStatus(name)


@pytest.mark.asyncio
async def test_result_upsert_is_keyed_by_the_item(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    question_id = (await env.session.execute(select(EvaluationQuestion.id))).scalar_one()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(question_id, "h", 0)],
    )
    (claimed,) = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=1
    )

    def payload(answer: str, cost: float | None) -> ResultPayload:
        return ResultPayload(answer, 1.0, None, None, None, 5, {"k": answer}, 3, 4, cost)

    for answer in ("first", "second"):
        await _items.upsert_result(
            env.session,
            organization_id=org_id,
            run_id=UUID(run_id),
            item=claimed,
            payload=payload(answer, 0.5),
        )
    await _items.upsert_result(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        item=claimed,
        payload=payload("third", None),
    )
    rows = list((await env.session.execute(select(EvaluationResult))).scalars())
    assert len(rows) == 1
    assert rows[0].generated_answer == "third" and rows[0].cost_usd is None
    assert rows[0].organization_id == org_id and rows[0].run_item_id == claimed.id


@pytest.mark.asyncio
async def test_result_upsert_survives_a_concurrent_insert(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    question_id = (await env.session.execute(select(EvaluationQuestion.id))).scalar_one()
    await _items.create_missing(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        specs=[ItemSpec(question_id, "h", 0)],
    )
    (claimed,) = await _items.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=1
    )
    payload = ResultPayload("a", None, None, None, None, None, {})
    real_flush = env.session.flush
    state = {"raised": False}

    async def flaky_flush(*args: Any, **kwargs: Any) -> None:
        if not state["raised"] and any(isinstance(o, EvaluationResult) for o in env.session.new):
            state["raised"] = True
            raise IntegrityError("insert", {}, Exception("duplicate"))
        await real_flush(*args, **kwargs)

    monkeypatch.setattr(env.session, "flush", flaky_flush)
    await _items.upsert_result(
        env.session, organization_id=org_id, run_id=UUID(run_id), item=claimed, payload=payload
    )
    assert state["raised"] is True
    assert len(list((await env.session.execute(select(EvaluationResult))).scalars())) == 1


@pytest.mark.asyncio
async def test_result_upsert_gives_up_after_two_conflicts(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from sqlalchemy.exc import IntegrityError

    env, run_id, org_id = await _setup(db_session, monkeypatch, ["q1"])
    item = ClaimedItem(uuid4(), uuid4(), "h", 0, 0, 1)

    async def always(*_: Any, **__: Any) -> None:
        raise IntegrityError("insert", {}, Exception("duplicate"))

    monkeypatch.setattr(env.session, "flush", always)
    with pytest.raises(RuntimeError, match="did not settle"):
        await _items.upsert_result(
            env.session,
            organization_id=org_id,
            run_id=UUID(run_id),
            item=item,
            payload=ResultPayload(None, None, None, None, None, None, {}),
        )


@pytest.mark.asyncio
async def test_cancel_request_states_and_tenant_isolation(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    rid = UUID(run_id)
    # Another organization sees nothing and changes nothing.
    assert await _control.request_cancel(env.session, organization_id=uuid4(), run_id=rid) is None
    assert (await _row(env.session, run_id)).status == "queued"
    assert await _control.get(env.session, organization_id=uuid4(), run_id=rid) is None
    # Queued: cancelled at once.
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelled"
    )
    run = await _row(env.session, run_id)
    assert (run.status, run.outcome) == ("cancelled", "cancelled")
    assert run.cancel_requested_at is not None and run.completed_at is not None
    # Finished: unchanged.
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelled"
    )
    # Running: cancelling, and a second request keeps the first timestamp.
    await env.session.execute(
        update(EvaluationRun)
        .where(EvaluationRun.id == rid)
        .values(status="running", cancel_requested_at=None)
    )
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelling"
    )
    first = (await _row(env.session, run_id)).cancel_requested_at
    assert (
        await _control.request_cancel(env.session, organization_id=org_id, run_id=rid)
        == "cancelling"
    )
    assert (await _row(env.session, run_id)).cancel_requested_at == first


@pytest.mark.asyncio
async def test_active_runs_per_organization_ignore_other_tenants(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    await env.session.execute(
        update(EvaluationRun).where(EvaluationRun.id == UUID(run_id)).values(status="running")
    )
    await env.session.commit()
    assert (
        await _control.count_active_for_org(
            env.session, organization_id=org_id, exclude_run_id=uuid4()
        )
        == 1
    )
    assert (
        await _control.count_active_for_org(
            env.session, organization_id=org_id, exclude_run_id=UUID(run_id)
        )
        == 0
    )
    assert (
        await _control.count_active_for_org(
            env.session, organization_id=uuid4(), exclude_run_id=uuid4()
        )
        == 0
    )


@pytest.mark.asyncio
async def test_merge_config_on_a_missing_run_is_a_no_op(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = await _setup(db_session, monkeypatch)
    await _control.merge_config(env.session, organization_id=org_id, run_id=uuid4(), patch={"a": 1})
    await _control.merge_config(
        env.session,
        organization_id=org_id,
        run_id=UUID(run_id),
        patch={"a": 1},
        state_patch={"b": 2},
    )
    await _control.merge_config(
        env.session, organization_id=org_id, run_id=UUID(run_id), patch={}, state_patch={"c": 3}
    )
    config = (await _row(env.session, run_id)).config
    assert config["a"] == 1 and config["engine_state"] == {"b": 2, "c": 3}
