"""Evaluation status helpers and processing-event edge cases in worker status tracking."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.models.enums import EvaluationRunStatus
from app.models.evaluation import EvaluationRun
from app.workers import status_tracking


@pytest.fixture
def local_session(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> AsyncSession:
    factory = async_sessionmaker(bind=db_session.bind, class_=AsyncSession, expire_on_commit=False)
    monkeypatch.setattr(status_tracking, "SessionLocal", factory)
    return db_session


async def _seed_run(session: AsyncSession) -> EvaluationRun:
    run = EvaluationRun(evaluation_set_id=uuid4(), status=EvaluationRunStatus.queued.value)
    session.add(run)
    await session.commit()
    return run


async def test_get_evaluation_status_returns_status_or_none(local_session: AsyncSession) -> None:
    run = await _seed_run(local_session)
    assert await status_tracking._get_evaluation_status_async(str(run.id)) == "queued"
    assert await status_tracking._get_evaluation_status_async(str(uuid4())) is None


async def test_set_evaluation_status_updates_known_run_only(local_session: AsyncSession) -> None:
    run = await _seed_run(local_session)
    ok = await status_tracking._set_evaluation_status_async(
        str(run.id), status=EvaluationRunStatus.running, mark_started=True
    )
    assert ok is True
    await local_session.refresh(run)
    assert run.status == "running" and run.started_at is not None

    done = await status_tracking._set_evaluation_status_async(
        str(run.id), status=EvaluationRunStatus.completed, mark_completed=True
    )
    assert done is True
    await local_session.refresh(run)
    assert run.status == "completed" and run.completed_at is not None

    missing = await status_tracking._set_evaluation_status_async(
        str(uuid4()), status=EvaluationRunStatus.failed
    )
    assert missing is False


def test_evaluation_wrappers_forward_to_async_helpers(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_run(coro: Any) -> Any:
        frame = coro.cr_frame.f_locals
        name = coro.__qualname__
        coro.close()
        return (name, frame)

    monkeypatch.setattr(status_tracking, "_run", fake_run)
    name, local = status_tracking.get_evaluation_status("abc")
    assert name == "_get_evaluation_status_async" and local["evaluation_run_id"] == "abc"

    name, local = status_tracking.set_evaluation_status(
        "abc", status=EvaluationRunStatus.running, mark_started=True
    )
    assert name == "_set_evaluation_status_async"
    assert local["status"] is EvaluationRunStatus.running
    assert local["mark_started"] is True and local["mark_completed"] is False


async def test_processing_event_skipped_when_document_missing(
    local_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(status_tracking.settings, "realtime_events_enabled", True)
    recorded: list[Any] = []
    monkeypatch.setattr(
        status_tracking, "record_realtime_event", lambda *a, **k: recorded.append(a)
    )
    await status_tracking._record_processing_event(local_session, uuid4())
    assert recorded == []
