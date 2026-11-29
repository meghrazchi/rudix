"""Graph status updates and entity-extraction failure paths (coverage round 2)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.core.config import settings
from app.workers import document_tasks
from app.workers.ingestion.errors import DocumentPipelineTransientError


class FakeSession:
    def __init__(self) -> None:
        self.statements: list[str] = []
        self.commits = 0

    async def execute(self, statement: Any) -> None:
        self.statements.append(str(statement))

    async def commit(self) -> None:
        self.commits += 1


class FakeSessionLocal:
    def __init__(self, session: FakeSession, bind: Any = None) -> None:
        self.session = session
        self.kw = {"bind": bind}

    def __call__(self) -> Any:
        @asynccontextmanager
        async def cm() -> Any:
            yield self.session

        return cm()


class RecordingRepository:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls: list[dict[str, Any]] = []

    async def update_document_graph_status(self, session: Any, **kwargs: Any) -> None:
        if self.error is not None:
            raise self.error
        self.calls.append(kwargs)


@pytest.mark.asyncio
async def test_graph_status_update_is_skipped_on_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    session = FakeSession()
    bind = SimpleNamespace(dialect=SimpleNamespace(name="sqlite"))
    repo = RecordingRepository()
    monkeypatch.setattr(document_tasks, "SessionLocal", FakeSessionLocal(session, bind))
    monkeypatch.setattr(document_tasks, "_document_repository", repo)
    await document_tasks._update_document_graph_status_async(uuid4(), status="completed")
    assert repo.calls == [] and session.statements == []


@pytest.mark.asyncio
async def test_graph_status_update_sets_lock_timeout_and_commits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = FakeSession()
    repo = RecordingRepository()
    document_id, run_id = uuid4(), uuid4()
    postgres = SimpleNamespace(dialect=SimpleNamespace(name="postgresql"))
    monkeypatch.setattr(document_tasks, "SessionLocal", FakeSessionLocal(session, postgres))
    monkeypatch.setattr(document_tasks, "_document_repository", repo)
    await document_tasks._update_document_graph_status_async(
        document_id, status="extracting", run_id=run_id
    )
    assert "lock_timeout" in session.statements[0]
    assert repo.calls == [
        {
            "document_id": document_id,
            "graph_extraction_status": "extracting",
            "graph_extraction_run_id": run_id,
        }
    ]
    assert session.commits == 1


@pytest.mark.asyncio
async def test_graph_status_update_logs_and_skips_when_the_row_is_locked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    events: list[dict[str, Any]] = []
    monkeypatch.setattr(document_tasks, "SessionLocal", FakeSessionLocal(FakeSession()))
    monkeypatch.setattr(
        document_tasks, "_document_repository", RecordingRepository(RuntimeError("lock timeout"))
    )
    monkeypatch.setattr(document_tasks, "log_document_event", lambda **kw: events.append(kw))
    document_id = uuid4()
    await document_tasks._update_document_graph_status_async(document_id, status="completed")
    assert events == [
        {
            "event": "document.graph_status.lock_skipped",
            "document_id": str(document_id),
            "status_code": "completed",
        }
    ]


class BrokenGraph:
    """Records calls; ``finish_extraction_run`` itself fails, as when Neo4j just went away."""

    def __init__(self) -> None:
        self.finish_calls = 0

    async def start_extraction_run(self, **_: Any) -> None:
        return None

    async def clear_document_graph_facts(self, **_: Any) -> None:
        return None

    async def finish_extraction_run(self, **_: Any) -> None:
        self.finish_calls += 1
        raise RuntimeError("neo4j gone")


async def run_failing_extraction(
    monkeypatch: pytest.MonkeyPatch, *, strict: bool
) -> tuple[list[str], BrokenGraph]:
    statuses: list[str] = []
    graph = BrokenGraph()

    async def status(document_id: UUID, *, status: str, run_id: UUID | None = None) -> None:
        statuses.append(status)

    async def extract(**_: Any) -> Any:
        raise RuntimeError("llm down")

    monkeypatch.setattr(settings, "enterprise_graph_enabled", True)
    monkeypatch.setattr(settings, "feature_enable_entity_extraction", True)
    monkeypatch.setattr(settings, "entity_extraction_strict_mode", strict)
    monkeypatch.setattr(document_tasks, "_update_document_graph_status_async", status)
    monkeypatch.setattr(document_tasks, "_graph_service", graph)
    monkeypatch.setattr(
        document_tasks, "_entity_extraction_service", SimpleNamespace(extract_from_chunks=extract)
    )
    document = SimpleNamespace(
        id=uuid4(),
        organization_id=uuid4(),
        uploaded_by_user_id=uuid4(),
        language="en",
        graph_extraction_run_id=None,
    )
    result = await document_tasks._run_document_graph_extraction_async(
        document,
        request_id=None,
        organization_id=None,
        user_id=None,
        pipeline_type="document.process",
        chunk_pairs=[(0, "Alpha")],
        chunk_id_by_index={0: uuid4()},
        page_by_index={0: 1},
    )
    assert result == {"entity_count": 0, "relation_count": 0}
    return statuses, graph


@pytest.mark.asyncio
async def test_entity_failure_survives_a_failing_run_finish_when_lenient(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    statuses, graph = await run_failing_extraction(monkeypatch, strict=False)
    assert graph.finish_calls == 1
    assert "failed" not in statuses


@pytest.mark.asyncio
async def test_entity_failure_in_strict_mode_raises_after_marking_failed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(DocumentPipelineTransientError) as raised:
        await run_failing_extraction(monkeypatch, strict=True)
    assert raised.value.error_details["code"] == "ENTITY_EXTRACTION_FAILED"
