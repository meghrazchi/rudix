"""The graph step of ``documents.delete`` (R14-04): removal, safe errors, related re-sync."""

from __future__ import annotations

from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from ingestion_golden_support import (
    FakeEmbeddings,  # noqa: F401  (sets the strict-settings environment first)
)

from app.workers.ingestion import deletion, deletion_graph

ORG = uuid4()
DOC = uuid4()
RELATED = uuid4()


class _Deps:
    def __init__(self, result: Any = None, error: Exception | None = None) -> None:
        self.events: list[dict[str, Any]] = []
        self.calls: list[dict[str, Any]] = []
        self.commits = 0
        deps = self

        class Graph:
            async def clear_document_graph_facts(self, **kwargs: Any) -> Any:
                deps.calls.append(kwargs)
                if error is not None:
                    raise error
                return result

        self.graph_service = Graph()

        class Session:
            async def commit(self) -> None:
                deps.commits += 1

        @asynccontextmanager
        async def session_local() -> Any:
            yield Session()

        self.SessionLocal = session_local

    def log_document_event(self, **kwargs: Any) -> None:
        self.events.append(kwargs)


@pytest.fixture(autouse=True)
def _no_live_vector_store(monkeypatch: pytest.MonkeyPatch) -> None:
    async def noop(document: Any) -> None:
        return None

    monkeypatch.setattr(deletion_graph, "remove_document_vector", noop)


async def _remove(deps: _Deps) -> list[UUID]:
    document = SimpleNamespace(id=DOC, organization_id=ORG)
    return await deletion_graph.remove_document_graph(
        deps, document, request_id="req", organization_id=str(ORG), user_id="u"
    )


@pytest.mark.asyncio
async def test_removal_returns_related_documents() -> None:
    deps = _Deps({"related_document_ids": [str(RELATED), "not-a-uuid"]})
    assert await _remove(deps) == [RELATED]
    assert deps.calls == [
        {"organization_id": ORG, "document_id": DOC, "delete_document_node": True}
    ]
    assert deps.events == []


@pytest.mark.asyncio
async def test_removal_failure_is_logged_with_the_class_only() -> None:
    deps = _Deps(error=RuntimeError("bolt://secret-host:7687 refused"))
    assert await _remove(deps) == []
    assert deps.events[0]["stage"] == "delete_graph"
    assert deps.events[0]["stage_status"] == "failed"
    assert deps.events[0]["error_type"] == "RuntimeError"
    assert "secret-host" not in str(deps.events)


@pytest.mark.asyncio
async def test_a_failed_graph_delete_is_recorded() -> None:
    deps = _Deps({"document_graph_delete_failed": True, "related_document_ids": [str(RELATED)]})
    assert await _remove(deps) == []
    assert deps.events[0]["error_type"] == "GraphDeleteFailed"


@pytest.mark.asyncio
async def test_a_result_without_counts_names_no_document() -> None:
    assert await _remove(_Deps(None)) == []


@pytest.mark.asyncio
async def test_resync_queues_related_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[list[UUID], str]] = []

    async def request(session: Any, ids: list[UUID], *, reason: str) -> int:
        seen.append((list(ids), reason))
        return len(ids)

    monkeypatch.setattr(deletion_graph, "request_relation_sync", request)
    deps = _Deps()
    assert await deletion_graph.resync_related_documents(deps, [], organization_id=str(ORG)) == 0
    assert seen == []
    queued = await deletion_graph.resync_related_documents(
        deps, [RELATED], organization_id=str(ORG)
    )
    assert queued == 1 and deps.commits == 1
    assert seen == [([RELATED], "document_deleted")]


@pytest.mark.asyncio
async def test_resync_failure_never_raises(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async def request(*_: Any, **__: Any) -> int:
        raise RuntimeError("postgres://user:secret@db")

    monkeypatch.setattr(deletion_graph, "request_relation_sync", request)
    deps = _Deps()
    assert await deletion_graph.resync_related_documents(deps, [RELATED], organization_id="o") == 0
    assert deps.commits == 0
    assert "secret@db" not in caplog.text


def test_the_delete_flow_uses_the_graph_step() -> None:
    assert deletion.remove_document_graph is deletion_graph.remove_document_graph
    assert deletion.resync_related_documents is deletion_graph.resync_related_documents
