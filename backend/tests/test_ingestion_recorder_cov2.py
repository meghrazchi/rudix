"""Resume and telemetry-failure branches of ``PipelineRunRecorder`` (coverage round 2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.core.config import settings
from app.workers import document_tasks
from app.workers.ingestion.recorder import PipelineRunRecorder


class Result:
    def __init__(self, row: Any = None, scalar: Any = None) -> None:
        self.row = row
        self.scalar = scalar

    def first(self) -> Any:
        return self.row

    def scalar_one_or_none(self) -> Any:
        return self.scalar


class FakeSession:
    def __init__(self, results: list[Any] | Exception) -> None:
        self.results = results

    async def execute(self, statement: Any) -> Result:
        if isinstance(self.results, Exception):
            raise self.results
        return self.results.pop(0)

    @asynccontextmanager
    async def begin(self) -> Any:
        yield


def install(
    monkeypatch: pytest.MonkeyPatch, session: FakeSession, repo: Any = None
) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []

    @asynccontextmanager
    async def session_local() -> Any:
        yield session

    monkeypatch.setattr(document_tasks, "SessionLocal", session_local)
    monkeypatch.setattr(document_tasks, "_pipeline_repository", repo)
    monkeypatch.setattr(document_tasks, "log_document_event", lambda **kw: events.append(kw))
    monkeypatch.setattr(settings, "feature_enable_pipeline_explorer", True)
    return events


async def resume(existing: Any, document_uuid: Any = None) -> PipelineRunRecorder | None:
    return await PipelineRunRecorder._resume(
        existing,
        document_id="doc",
        organization_id="org",
        user_id="user",
        document_uuid=document_uuid or uuid4(),
    )


@pytest.mark.asyncio
async def test_resume_requires_a_run_id_and_the_feature(monkeypatch: pytest.MonkeyPatch) -> None:
    events = install(monkeypatch, FakeSession([]))
    assert await resume(None) is None
    assert await resume("not-a-uuid") is None
    monkeypatch.setattr(settings, "feature_enable_pipeline_explorer", False)
    assert await resume(str(uuid4())) is None
    assert events == []


@pytest.mark.asyncio
async def test_resume_of_an_unknown_run_starts_fresh(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, FakeSession([Result(row=None)]))
    assert await resume(str(uuid4())) is None


@pytest.mark.asyncio
async def test_resume_lookup_failure_is_logged_not_raised(monkeypatch: pytest.MonkeyPatch) -> None:
    events = install(monkeypatch, FakeSession(RuntimeError("db unavailable")))
    assert await resume(str(uuid4())) is None
    assert events == [
        {
            "event": "document.pipeline.telemetry.failed",
            "document_id": "doc",
            "organization_id": "org",
            "user_id": "user",
            "error": "RuntimeError",
            "telemetry_operation": "resume_run",
        }
    ]


@pytest.mark.asyncio
async def test_resume_continues_at_the_next_event_sequence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    run_id = uuid4()
    naive_start = datetime(2026, 1, 2, 3, 4, 5)
    install(monkeypatch, FakeSession([Result(row=(naive_start,)), Result(scalar=6)]))
    recorder = await resume(str(run_id))
    assert recorder is not None
    assert recorder.run_id == run_id
    assert recorder.run_started_at == naive_start.replace(tzinfo=UTC)
    assert recorder._sequence == 7
    install(monkeypatch, FakeSession([Result(row=(None,)), Result(scalar=None)]))
    first = await resume(str(run_id))
    assert first is not None and first._sequence == 0
    assert first.run_started_at.tzinfo is not None


class FailingRepository:
    async def create_pipeline_event(self, session: Any, **kwargs: Any) -> None:
        raise RuntimeError("write failed")

    async def update_pipeline_run(self, session: Any, **kwargs: Any) -> None:
        raise RuntimeError("update failed")


def recorder() -> PipelineRunRecorder:
    return PipelineRunRecorder(
        run_id=uuid4(),
        run_started_at=datetime.now(UTC),
        document_id="doc",
        organization_id="org",
        user_id="user",
    )


@pytest.mark.asyncio
async def test_event_and_run_write_failures_are_logged(monkeypatch: pytest.MonkeyPatch) -> None:
    events = install(monkeypatch, FakeSession([]), FailingRepository())
    rec = recorder()
    await rec.emit_stage(stage="chunk", stage_status="completed")
    await rec.finalize_run(status="completed")
    assert [e["telemetry_operation"] for e in events] == ["create_stage_event", "update_run"]
    assert events[0]["stage"] == "chunk" and events[0]["error"] == "write failed"
    assert events[1]["status"] == "completed" and events[1]["error"] == "update failed"
    # The failed write did not advance the event sequence or hide the open stage.
    assert rec._sequence == 0
    # A recorder without a run is a no-op.
    quiet = PipelineRunRecorder(
        run_id=None,
        run_started_at=datetime.now(UTC),
        document_id="doc",
        organization_id=None,
        user_id=None,
    )
    await quiet.emit_stage(stage="chunk", stage_status="started")
    await quiet.finalize_run(status="failed")
    assert len(events) == 2
