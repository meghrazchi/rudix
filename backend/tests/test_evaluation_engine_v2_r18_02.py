"""Run engine v2 (R18-02): plan, batched work, resume, cancel, budget, finalize."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.ai.providers.errors import ProviderTimeoutError
from app.domains.evaluations.repositories.run_control import RunControlRepository
from app.models.enums import EvaluationRunItemStatus as ItemStatus
from app.models.evaluation import (
    EvaluationQuestion,
    EvaluationResult,
    EvaluationRun,
    EvaluationRunItem,
)
from app.workers.base_task import TransientTaskError
from app.workers.evaluation.engine import item as item_module
from app.workers.evaluation.engine.entry import drive
from app.workers.evaluation.engine.plan import plan_run
from tests.evaluation_engine_support import Env, make_env, seed
from tests.test_evaluation_worker import _fake_rerank_provider  # noqa: F401

_control = RunControlRepository()


async def _run_row(session: AsyncSession, run_id: str) -> EvaluationRun:
    run = (
        await session.execute(select(EvaluationRun).where(EvaluationRun.id == UUID(run_id)))
    ).scalar_one()
    await session.refresh(run)
    return run


async def _items(session: AsyncSession, run_id: str) -> list[EvaluationRunItem]:
    rows = (
        await session.execute(
            select(EvaluationRunItem).where(EvaluationRunItem.evaluation_run_id == UUID(run_id))
        )
    ).scalars()
    return list(rows.all())


async def _result_count(session: AsyncSession, run_id: str) -> int:
    return int(
        (
            await session.execute(
                select(func.count(EvaluationResult.id)).where(
                    EvaluationResult.evaluation_run_id == UUID(run_id)
                )
            )
        ).scalar_one()
    )


async def _start(env: Env, run_id: str, **kwargs: Any) -> dict[str, Any]:
    return await drive(run_id, request_id=None, organization_id=None, user_id=None, **kwargs)


async def _mark_v2(session: AsyncSession, run_id: str) -> None:
    run = await _run_row(session, run_id)
    run.config = {**run.config, "run_engine": "v2"}
    await session.commit()


@pytest.fixture
async def env_three(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> tuple[Env, str, UUID]:
    run_id, org_id, doc_id, chunk_id = await seed(db_session, ["q1", "q2", "q3"])
    env = make_env(db_session, monkeypatch, document_id=doc_id, chunk_id=chunk_id)
    await _mark_v2(db_session, run_id)
    return env, run_id, org_id


@pytest.mark.asyncio
async def test_happy_path_runs_all_items_and_finalizes_once(
    env_three: tuple[Env, str, UUID],
) -> None:
    env, run_id, _ = env_three
    result = await _start(env, run_id)
    assert result["status"] == "completed"
    assert result["outcome"] == "passed"
    assert result["finalized"] is True
    run = await _run_row(env.session, run_id)
    assert run.status == "completed"
    assert run.outcome == "passed"
    assert (run.items_total, run.items_done, run.items_errored) == (3, 3, 0)
    assert run.started_at is not None and run.completed_at is not None
    assert run.summary is not None and run.summary == run.config["metrics_summary"]
    assert run.summary["run"]["engine"] == "v2"
    assert run.summary["run"]["pinned"]["dataset_version_id"] is None
    estimate = run.summary["run"]["estimate"]
    assert (estimate["basis"], estimate["items"], estimate["estimate"]) == ("heuristic", 3, True)
    assert (run.total_input_tokens, run.total_output_tokens) == (120, 42)
    rows = await _items(env.session, run_id)
    assert {row.status for row in rows} == {"scored"}
    results = (
        await env.session.execute(
            select(EvaluationResult).where(EvaluationResult.evaluation_run_id == UUID(run_id))
        )
    ).scalars()
    assert {r.run_item_id for r in results} == {row.id for row in rows}


@pytest.mark.asyncio
async def test_duplicate_delivery_after_finish_changes_nothing(
    env_three: tuple[Env, str, UUID],
) -> None:
    env, run_id, _ = env_three
    await _start(env, run_id)
    calls = sum(env.retrieval.calls.values())
    again = await _start(env, run_id)
    assert again["status"] == "skipped"
    assert sum(env.retrieval.calls.values()) == calls
    assert await _result_count(env.session, run_id) == 3


@pytest.mark.asyncio
async def test_permanent_error_marks_item_errored_with_safe_code(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_error_rate_min_items", 100)
    env.retrieval.script["q2"] = [ValueError("secret provider detail")]
    result = await _start(env, run_id)
    assert result["status"] == "completed"
    assert result["outcome"] == "completed_with_errors"
    errored = [row for row in await _items(env.session, run_id) if row.status == "errored"]
    assert [row.error_code for row in errored] == ["item_failed"]
    failed = (
        await env.session.execute(
            select(EvaluationResult).where(EvaluationResult.run_item_id == errored[0].id)
        )
    ).scalar_one()
    assert "secret" not in str(failed.details)
    assert failed.details["error_code"] == "item_failed"
    run = await _run_row(env.session, run_id)
    assert run.items_errored == 1
    assert run.summary["question_failure_count"] == 1


@pytest.mark.asyncio
async def test_transient_error_is_retried_then_scores(env_three: tuple[Env, str, UUID]) -> None:
    env, run_id, _ = env_three
    env.retrieval.script["q1"] = [ProviderTimeoutError("t"), ProviderTimeoutError("t")]
    result = await _start(env, run_id)
    assert result["outcome"] == "passed"
    assert env.retrieval.calls["q1"] == 3
    item = next(row for row in await _items(env.session, run_id) if row.attempt == 3)
    assert item.status == "scored"


@pytest.mark.asyncio
async def test_transient_error_exhausts_attempts(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_max_error_rate", 1.0)
    env.retrieval.script["q1"] = [ProviderTimeoutError("t")] * 5
    await _start(env, run_id)
    assert env.retrieval.calls["q1"] == settings.evaluation_item_max_attempts
    errored = [row for row in await _items(env.session, run_id) if row.status == "errored"]
    assert [(row.error_code, row.attempt) for row in errored] == [("provider_timeout", 3)]


@pytest.mark.asyncio
async def test_abort_mid_batch_then_resume_leaves_no_duplicates(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    real = item_module.execute_item
    seen: list[str] = []

    async def flaky(ctx: Any, runtime: Any, claimed: Any, question: Any) -> Any:
        seen.append(question.question)
        if question.question == "q2":
            raise RuntimeError("db went away")
        return await real(ctx, runtime, claimed, question)

    monkeypatch.setattr("app.workers.evaluation.engine.work.execute_item", flaky)
    with pytest.raises(TransientTaskError):
        await _start(env, run_id)
    statuses = sorted(row.status for row in await _items(env.session, run_id))
    assert statuses == ["pending", "pending", "scored"]
    assert await _result_count(env.session, run_id) == 1

    monkeypatch.setattr("app.workers.evaluation.engine.work.execute_item", real)
    result = await _start(env, run_id)
    assert result["status"] == "completed"
    assert await _result_count(env.session, run_id) == 3
    assert env.retrieval.calls["q1"] == 1  # the finished item was not run again


async def _planned_with_running_items(
    env: Env, run_id: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A worker planned the run, claimed two items and died."""
    with monkeypatch.context() as scoped:
        scoped.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
        first = await _start(env, run_id)
    assert first["continued"] is True
    for row in (await _items(env.session, run_id))[:2]:
        row.status = "running"
        row.attempt = 1
    await env.session.commit()


async def _set_lease(env: Env, run_id: str, *, owner: str, seconds: int) -> None:
    run = await _run_row(env.session, run_id)
    state = dict(run.config.get("engine_state") or {})
    expires = datetime.now(UTC) + timedelta(seconds=seconds)
    state["lease"] = {"owner": owner, "expires_at": expires.isoformat()}
    run.config = {**run.config, "engine_state": state}
    await env.session.commit()


@pytest.mark.asyncio
async def test_killed_worker_items_resume_once_the_lease_has_expired(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    await _planned_with_running_items(env, run_id, monkeypatch)
    await _set_lease(env, run_id, owner="dead-worker", seconds=-5)
    done = await _start(env, run_id)
    assert done["status"] == "completed"
    assert await _result_count(env.session, run_id) == 3
    assert {r.status for r in await _items(env.session, run_id)} == {"scored"}


@pytest.mark.asyncio
async def test_a_delivery_without_the_lease_does_nothing_and_comes_back(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    await _planned_with_running_items(env, run_id, monkeypatch)
    await _set_lease(env, run_id, owner="live-worker", seconds=300)
    enqueued = len(env.enqueued)
    busy = await _start(env, run_id)
    assert busy["status"] == "busy"
    # It comes back when the lease would have expired (capped), so nothing is left unqueued.
    assert len(env.enqueued) == enqueued + 1
    assert env.enqueued[-1]["countdown"] == settings.evaluation_run_lease_seconds
    assert sum(env.retrieval.calls.values()) == 0
    statuses = sorted(r.status for r in await _items(env.session, run_id))
    assert statuses == ["pending", "running", "running"]
    state = (await _run_row(env.session, run_id)).config["engine_state"]
    assert state["lease"]["owner"] == "live-worker"


@pytest.mark.asyncio
async def test_the_lease_is_released_when_the_delivery_ends(
    env_three: tuple[Env, str, UUID],
) -> None:
    env, run_id, _ = env_three
    await _start(env, run_id)
    assert "lease" not in (await _run_row(env.session, run_id)).config["engine_state"]


@pytest.mark.asyncio
async def test_cancel_between_items_skips_the_rest(env_three: tuple[Env, str, UUID]) -> None:
    env, run_id, org_id = env_three

    async def cancel_on_q2(question: str) -> None:
        if question == "q2":
            await _control_cancel(env, org_id, run_id)

    env.retrieval.on_call = cancel_on_q2
    result = await _start(env, run_id)
    assert result["status"] == "cancelled"
    assert result["outcome"] == "cancelled"
    statuses = sorted(row.status for row in await _items(env.session, run_id))
    assert statuses.count("skipped") >= 1
    assert "pending" not in statuses and "running" not in statuses
    run = await _run_row(env.session, run_id)
    assert run.cancel_requested_at is not None and run.completed_at is not None
    assert await _result_count(env.session, run_id) == statuses.count("scored")


async def _control_cancel(env: Env, org_id: UUID, run_id: str) -> None:
    from app.workers import evaluation_tasks

    async with evaluation_tasks.SessionLocal() as session:
        await _control.request_cancel(session, organization_id=org_id, run_id=UUID(run_id))
        await session.commit()


@pytest.mark.asyncio
async def test_budget_stop_marks_budget_exceeded(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    monkeypatch.setattr(settings, "evaluation_max_run_tokens", 100)
    result = await _start(env, run_id)
    assert result["status"] == "failed"
    assert result["outcome"] == "budget_exceeded"
    run = await _run_row(env.session, run_id)
    assert run.error_code == "budget_exceeded"
    statuses = sorted(row.status for row in await _items(env.session, run_id))
    assert statuses == ["scored", "scored", "skipped"]
    assert run.summary["run"]["stop_reason"] == "budget_exceeded"


@pytest.mark.asyncio
async def test_cost_budget_stops_too(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    monkeypatch.setattr(settings, "evaluation_max_run_cost_usd", 0.000001)
    result = await _start(env, run_id)
    assert result["outcome"] == "budget_exceeded"


@pytest.mark.asyncio
async def test_error_rate_stops_and_fails_the_run(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_batch_size", 1)
    for question in ("q1", "q2", "q3"):
        env.retrieval.script[question] = [ValueError("x")]
    result = await _start(env, run_id)
    assert result["status"] == "failed"
    assert result["outcome"] == "failed"
    run = await _run_row(env.session, run_id)
    assert run.error_code == "error_rate_exceeded"
    statuses = sorted(row.status for row in await _items(env.session, run_id))
    assert "pending" not in statuses and statuses.count("skipped") >= 1


@pytest.mark.asyncio
async def test_error_rate_at_the_end_fails_a_small_run(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_error_rate_min_items", 100)
    monkeypatch.setattr(settings, "evaluation_max_error_rate", 0.3)
    env.retrieval.script["q1"] = [ValueError("x")]
    env.retrieval.script["q2"] = [ValueError("x")]
    result = await _start(env, run_id)
    assert result["status"] == "failed"
    assert (await _run_row(env.session, run_id)).error_code == "error_rate_exceeded"


@pytest.mark.asyncio
async def test_all_items_failed_is_failed(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_max_error_rate", 1.0)
    monkeypatch.setattr(settings, "evaluation_error_rate_min_items", 100)
    for question in ("q1", "q2", "q3"):
        env.retrieval.script[question] = [ValueError("x")]
    result = await _start(env, run_id)
    assert result["status"] == "failed"
    assert (await _run_row(env.session, run_id)).error_code == "item_failed"


@pytest.mark.asyncio
async def test_time_slice_hands_over_and_resumes(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = env_three
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    first = await _start(env, run_id)
    assert first["continued"] is True
    assert env.enqueued[-1]["run_id"] == run_id
    assert (await _run_row(env.session, run_id)).status == "running"
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 600)
    final = await _start(env, run_id)
    assert final["status"] == "completed"
    assert len(await _items(env.session, run_id)) == 3
    assert org_id is not None


@pytest.mark.asyncio
async def test_run_waits_when_the_organization_is_at_its_run_limit(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, org_id = env_three
    other = await _seed_second_run(env.session, org_id)
    monkeypatch.setattr(settings, "evaluation_max_concurrent_runs_per_org", 1)
    # The first run is "running" in another worker; this one must wait.
    await env.session.execute(
        update(EvaluationRun).where(EvaluationRun.id == UUID(other)).values(status="running")
    )
    await env.session.commit()
    result = await _start(env, run_id)
    assert result["deferred"] is True
    assert env.enqueued[-1]["countdown"] == settings.evaluation_run_defer_seconds
    assert (await _run_row(env.session, run_id)).status == "queued"
    assert await _items(env.session, run_id) == []


async def _seed_second_run(session: AsyncSession, org_id: UUID) -> str:
    from app.domains.evaluations.repositories.evaluations import EvaluationRepository

    repo = EvaluationRepository()
    evaluation_set = await repo.create_evaluation_set(
        session, organization_id=org_id, name="Second"
    )
    run = await repo.create_evaluation_run(
        session, evaluation_set_id=evaluation_set.id, config={}, organization_id=org_id
    )
    await session.commit()
    return str(run.id)


@pytest.mark.asyncio
async def test_too_many_items_fails_before_creating_any(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_max_items_per_run", 2)
    result = await _start(env, run_id)
    assert result["status"] == "failed"
    run = await _run_row(env.session, run_id)
    assert run.error_code == "too_many_items"
    assert await _items(env.session, run_id) == []


@pytest.mark.asyncio
async def test_question_edited_after_plan_errors_the_item(
    env_three: tuple[Env, str, UUID], monkeypatch: pytest.MonkeyPatch
) -> None:
    env, run_id, _ = env_three
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 0)
    await _start(env, run_id)  # plans, does no work
    question = (
        await env.session.execute(
            select(EvaluationQuestion).where(EvaluationQuestion.question == "q3")
        )
    ).scalar_one()
    question.question = "q3 edited"
    await env.session.commit()
    monkeypatch.setattr(settings, "evaluation_batch_time_budget_seconds", 600)
    await _start(env, run_id)
    errored = [row for row in await _items(env.session, run_id) if row.status == "errored"]
    assert [row.error_code for row in errored] == ["question_changed"]


@pytest.mark.asyncio
async def test_replanning_creates_no_item_twice(env_three: tuple[Env, str, UUID]) -> None:
    env, run_id, _ = env_three
    await _start(env, run_id)
    from app.workers.evaluation.engine.entry import _load_context

    ctx, _docs = await _load_context(
        run_id, UUID(run_id), request_id=None, organization_id=None, user_id=None
    )
    again = await plan_run(ctx, [])
    assert again.already_planned is True
    assert len(await _items(env.session, run_id)) == 3


@pytest.mark.asyncio
async def test_two_workers_never_claim_the_same_item(env_three: tuple[Env, str, UUID]) -> None:
    from app.domains.evaluations.repositories.run_items import RunItemRepository

    env, run_id, org_id = env_three
    await _start(env, run_id)
    await env.session.execute(
        update(EvaluationRunItem).values(status=ItemStatus.pending.value, attempt=0)
    )
    await env.session.commit()
    repo = RunItemRepository()
    first = await repo.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=2
    )
    second = await repo.claim_pending(
        env.session, organization_id=org_id, run_id=UUID(run_id), target_index=0, limit=2
    )
    assert len(first) == 2 and len(second) == 1
    assert not {i.id for i in first} & {i.id for i in second}
