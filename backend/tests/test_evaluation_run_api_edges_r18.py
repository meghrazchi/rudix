"""Edge paths of the run routes and schedules (R18-09, R18-11)."""

# ruff: noqa: F811  (the imported client fixture is used by argument name)

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession
from test_evaluation_run_api_r18_09 import BASE, NONE_ID, World, _body, _world
from test_quality_gate_service_account import client  # noqa: F401  (fixture)

from app.application.evaluations import (
    progress,
    run_actions,
    run_options,
    schedule_reports,
    schedule_runner,
)
from app.core import metrics_evaluation
from app.domains.evaluations.schemas.evaluations import EvaluationRunConfig
from app.domains.evaluations.services import run_comparison, schedule_times
from app.domains.evaluations.services.source_access import source_ids
from app.interfaces.http import evaluation_access
from app.models.document import Document
from app.models.enums import DocumentStatus, EvaluationRunStatus
from app.models.evaluation import EvaluationQuestion, EvaluationSet
from app.models.evaluation_schedule import EvaluationSchedule
from tests.evaluation_pinned_support import _items, _run, _start

pytestmark = [pytest.mark.isolation]
FLAG = "app.core.config.settings.feature_enable_evaluation_schedules"
ENGINE_FLAG = "app.core.config.settings.feature_enable_evaluation_run_engine_v2"
SCHEDULES = "/api/v1/evaluations/schedules"


async def test_pure_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    assert source_ids({"citations": [{"document_id": "nope"}, {}]}) == set()
    monkeypatch.setattr(progress, "_TRACKED_RUNS", 1)
    first, second = uuid4(), uuid4()
    assert progress.progress_due(first) and progress.progress_due(second)
    assert first not in progress._last
    with pytest.raises(schedule_times.ScheduleTimeError):
        schedule_times.next_run_after("0 0 31 4 *", "UTC", datetime(2026, 1, 1, tzinfo=UTC))

    seen: list[str] = []
    monkeypatch.setattr(metrics_evaluation, "is_metrics_enabled", lambda: True)
    monkeypatch.setattr(
        metrics_evaluation.SCHEDULE_TICKS_TOTAL,
        "labels",
        lambda result: seen.append(result) or SimpleNamespace(inc=lambda: None),
    )
    metrics_evaluation.record_schedule_tick("started")
    metrics_evaluation.record_schedule_tick("free text")
    assert seen == ["started", "other"]

    bad = SimpleNamespace(organization_id="x", user_id="y")
    monkeypatch.setattr(evaluation_access, "credential_acts_for_user", lambda _: True)
    for call in (evaluation_access.organization_of, evaluation_access.actor_user_of):
        with pytest.raises(HTTPException) as refused:
            call(bad)  # type: ignore[arg-type]
        assert refused.value.status_code == 403
    with pytest.raises(HTTPException) as unknown:
        evaluation_access.parse_id("zz", "Thing")
    assert unknown.value.status_code == 404
    request = SimpleNamespace(state=SimpleNamespace(request_id="r"), headers={})
    assert evaluation_access.request_id_of(request) == "r"  # type: ignore[arg-type]
    request = SimpleNamespace(state=SimpleNamespace(), headers={"x-request-id": "h"})
    assert evaluation_access.request_id_of(request) == "h"  # type: ignore[arg-type]

    for code, expected in (
        (422, ("configuration_invalid", True)),
        (409, ("previous_run_active", False)),
        (503, ("unavailable", False)),
    ):
        assert schedule_runner._failure(HTTPException(code)) == expected


async def test_option_refusals(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    run = await _run(db_session, world.run_id)
    evaluation_set = await db_session.get(EvaluationSet, run.evaluation_set_id)
    assert evaluation_set is not None

    async def code_of(call: Any) -> str:
        with pytest.raises(HTTPException) as refused:
            await call
        return str(refused.value.detail["code"])  # type: ignore[index]

    reingest = EvaluationRunConfig.model_construct(
        executor="chat_pipeline", chunking_profile_id="p", comparison_targets=[]
    )
    assert (
        await code_of(
            run_options.resolve_run_options(
                db_session,
                organization_id=world.org_id,
                evaluation_set=evaluation_set,
                config=reingest,
                dry_run=False,
            )
        )
        == "executor_not_allowed"
    )
    pinned = await client.post(
        f"{BASE}/run",
        headers=world.owner,
        json={**_body(world, dataset_version=1), "dry_run": True},
    )
    assert pinned.status_code == 200 and pinned.json()["judge"] is None
    monkeypatch.setattr(run_options, "snapshot_questions", lambda _: None)
    version = run_options.pinned_version(
        db_session, evaluation_set_id=evaluation_set.id, version_number=1
    )
    assert await code_of(version) == "dataset_snapshot_unavailable"
    monkeypatch.setattr(run_options, "snapshot_questions", lambda _: [{"id": NONE_ID}])
    version = run_options.pinned_version(
        db_session, evaluation_set_id=evaluation_set.id, version_number=1
    )
    assert await code_of(version) == "dataset_snapshot_unavailable"

    options = run_options.RunOptions(engine_v2=True, config_patch={})
    dry = run_options.dry_run_response(
        db_session,
        organization_id=world.org_id,
        user_id=None,
        evaluation_set=evaluation_set,
        config_payload={"top_k": "x"},
        options=options,
    )
    assert await code_of(dry) == "invalid_run_config"

    async def rejected(*args: Any, **kwargs: Any) -> Any:
        return SimpleNamespace(rejection="dataset_draft")

    monkeypatch.setattr(run_options, "resolve_pinned_dataset", rejected)
    refused = await client.post(
        f"{BASE}/run", headers=world.owner, json={**_body(world), "dry_run": True}
    )
    assert refused.json()["error"]["code"] == "dataset_draft"


async def test_action_refusals(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    base = f"{BASE}/runs/{world.run_id}"
    run = await _run(db_session, world.run_id)
    config = dict(run.config)

    async def post(path: str) -> str:
        response = await client.post(f"{base}/{path}", headers=world.owner)
        return str(response.json().get("error", {}).get("code") or response.json()["status"])

    run.config = {k: v for k, v in config.items() if k != "run_engine"}
    await db_session.commit()
    assert await post("retry") == "retry_not_supported"
    monkeypatch.setattr(ENGINE_FLAG, False)
    assert await post("cancel") == "cancel_not_supported"
    run.config = {**run.config, "trials": 2}
    await db_session.commit()
    assert await post("rerun") == "requires_run_engine_v2"
    run.config = {k: v for k, v in run.config.items() if k != "trials"}
    await db_session.commit()
    plain = await client.post(f"{base}/rerun", headers=world.owner)
    assert plain.status_code == 409  # the source run is still queued
    monkeypatch.setattr(ENGINE_FLAG, True)
    assert await post("cancel") == "cancelled"


async def test_retry_loses_the_race_and_works_without_a_user(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    assert (await _start(world.run_id))["status"] == "completed"
    item = (await _items(db_session, world.run_id))[0]
    item.status = "errored"
    await db_session.commit()
    run = await _run(db_session, world.run_id)
    retry = lambda: run_actions.retry_errored(  # noqa: E731
        db_session,
        principal=SimpleNamespace(),  # type: ignore[arg-type]
        organization_id=world.org_id,
        user_id=None,
        run=run,
        actor={},
        request_id=None,
        evaluation_repository=SimpleNamespace(),  # type: ignore[arg-type]
        audit_log_service=SimpleNamespace(record=_noop),  # type: ignore[arg-type]
        plan_enforcement_service=SimpleNamespace(record_usage=_noop),  # type: ignore[arg-type]
        run_evaluation_task=object(),
    )
    monkeypatch.setattr(run_actions, "_check_documents", _noop)
    monkeypatch.setattr(run_actions, "enqueue_evaluation", _noop)
    monkeypatch.setattr(run_actions, "ensure_can_start", _noop)
    assert await retry() == "queued"

    # Another retry took the run between the status check and the update.
    run.status = EvaluationRunStatus.completed.value

    async def counts(*args: Any, **kwargs: Any) -> dict[str, int]:
        return {"errored": 1}

    monkeypatch.setattr(run_actions._items, "status_counts", counts)
    with db_session.no_autoflush, pytest.raises(HTTPException) as lost:
        await retry()
    assert lost.value.status_code == 409


async def _noop(*args: Any, **kwargs: Any) -> None:
    return None


async def test_comparison_answers_follow_document_access_and_errors(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = await _world(db_session, monkeypatch)
    base = f"{BASE}/runs/{world.run_id}"
    empty = await client.get(f"{base}/export?format=json", headers=world.owner)
    assert empty.json() == []
    reference = f"/api/v1/evaluation-sets/{world.set_id}/reference-run"
    queued = await client.put(reference, headers=world.owner, json={"run_id": world.run_id})
    assert queued.status_code == 409
    review = {"metric": "relevance", "score": 1, "reason": "r"}
    item_url = f"{base}/items/{NONE_ID}/review"
    assert (await _start(world.run_id))["status"] == "completed"
    assert (await client.post(item_url, headers=world.owner, json=review)).status_code == 404

    question = (await _items(db_session, world.run_id))[0].evaluation_question_id
    row = await db_session.get(EvaluationQuestion, question)
    assert row is not None
    row.metadata_json = {"tags": ["leave"]}
    await db_session.commit()
    tagged = await client.get(f"{base}/items?tag=leave", headers=world.owner)
    assert len(tagged.json()["items"]) == 1
    item_id = tagged.json()["items"][0]["item_id"]

    async def changes(*args: Any, **kwargs: Any) -> dict[str, Any]:
        return {
            "items": [
                {
                    "question_id": str(question),
                    "change": "regressed",
                    "reference_item_id": item_id,
                    "candidate_item_id": NONE_ID,
                    "reference_answer": "kept",
                    "candidate_answer": "withheld",
                }
            ],
            "next_after_question_id": None,
        }

    monkeypatch.setattr(run_comparison, "changed_items", changes)
    shown = (await client.get(f"{base}/comparison/items", headers=world.owner)).json()
    assert shown["items"][0]["reference_answer"] == "kept"
    assert shown["items"][0]["reference_answer_restricted"] is False
    # Access is checked when the page is read, not when the run stored the answer.
    document = await db_session.get(Document, world.doc_id)
    assert document is not None
    document.status = DocumentStatus.deleted.value
    await db_session.commit()
    hidden = (await client.get(f"{base}/comparison/items", headers=world.owner)).json()
    assert hidden["items"][0]["reference_answer_restricted"] is True
    assert hidden["items"][0]["reference_answer"] is None
    stranger = await client.get(f"{base}/comparison/items", headers=world.stranger)
    assert stranger.status_code == 404

    async def invalid(*args: Any, **kwargs: Any) -> Any:
        raise run_comparison.ComparisonInvalidError("not comparable")

    monkeypatch.setattr(run_comparison, "changed_items", invalid)
    monkeypatch.setattr(run_comparison, "changed_question_ids", invalid)
    for path in ("/comparison/items", "/items?changed=any"):
        assert (await client.get(f"{base}{path}", headers=world.owner)).status_code == 409


async def test_review_conflict_is_409(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.interfaces.http import evaluation_run_actions

    world = await _world(db_session, monkeypatch)

    async def conflict(*args: Any, **kwargs: Any) -> Any:
        raise evaluation_run_actions.ReviewConflictError("busy")

    monkeypatch.setattr(evaluation_run_actions, "record_review", conflict)
    response = await client.post(
        f"{BASE}/runs/{world.run_id}/items/{NONE_ID}/review",
        headers=world.owner,
        json={"metric": "relevance", "score": 1, "reason": "r"},
    )
    assert response.status_code == 409


async def test_poll_edges(
    client: AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    world: World = await _world(db_session, monkeypatch)
    monkeypatch.setattr(FLAG, True)
    body = {"evaluation_set_id": world.set_id, "name": "n", "cron": "0 2 * * *"}
    bad = await client.post(
        SCHEDULES, headers=world.owner, json={**body, "evaluation_set_id": "zz"}
    )
    assert bad.status_code == 404
    created = [
        (await client.post(SCHEDULES, headers=world.owner, json=body)).json()["schedule_id"]
        for _ in range(2)
    ]
    first = (await client.get(f"{SCHEDULES}?limit=1", headers=world.owner)).json()
    rest = await client.get(
        f"{SCHEDULES}?limit=1&after_id={first['next_after_id']}", headers=world.owner
    )
    assert rest.json()["next_after_id"] is None
    schedule_id = UUID(created[0])
    now = datetime.now(tz=UTC)
    ids = {"organization_id": world.org_id, "schedule_id": schedule_id}

    async def start(moment: datetime) -> None:
        await schedule_runner.start_due(db_session, now=moment, run_task=object(), **ids)

    await start(now)  # not due
    assert await schedule_reports.report_run(db_session, **ids) == 0  # nothing to report
    real_patch = schedule_runner.repository.patch

    async def lost(*args: Any, **kwargs: Any) -> bool:
        return False

    monkeypatch.setattr(schedule_runner.repository, "patch", lost)
    await start(now + timedelta(days=3))  # claim lost
    row = await db_session.get(EvaluationSchedule, schedule_id)
    assert row is not None
    await db_session.refresh(row)
    row.notify_run_id = UUID(world.run_id)
    await db_session.commit()
    assert await schedule_reports.report_run(db_session, **ids) == 0  # claim lost
    monkeypatch.setattr(schedule_runner.repository, "patch", real_patch)

    async def incomparable(*args: Any, **kwargs: Any) -> Any:
        raise run_comparison.ComparisonNotFoundError("no reference")

    monkeypatch.setattr(schedule_reports, "compare_runs", incomparable)
    assert (await _start(world.run_id))["status"] == "completed"
    await db_session.refresh(row)
    row.notify_run_id = UUID(world.run_id)
    await db_session.commit()
    assert await schedule_reports.report_run(db_session, **ids) == 0
    await db_session.refresh(row)
    run = await _run(db_session, world.run_id)
    run.status = "cancelled"
    row.notify_run_id = run.id
    await db_session.commit()
    assert await schedule_reports.report_run(db_session, **ids) == 0

    await db_session.refresh(row)
    row.cron = "broken"
    await db_session.commit()
    await start(now + timedelta(days=3))
    await db_session.refresh(row)
    assert row.enabled is False and row.next_run_at is None
    await start(now + timedelta(days=4))  # disabled

    @asynccontextmanager
    async def factory() -> AsyncIterator[AsyncSession]:
        yield db_session

    async def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(schedule_runner, "start_due", broken)
    counts = await schedule_runner.run_due_schedules(
        run_task=object(), now=now + timedelta(days=9), session_factory=factory
    )
    assert counts["errors"] == 1


def test_schedule_task_runs_the_poll(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.workers.evaluation import tasks

    async def poll(**kwargs: Any) -> dict[str, int]:
        return {"due": 0}

    monkeypatch.setattr(schedule_runner, "run_due_schedules", poll)
    assert tasks.run_due_evaluation_schedules.run() == {"due": 0}
