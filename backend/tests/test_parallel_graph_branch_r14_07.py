"""R14-07: the graph retrieval branch runs concurrently on its own database session."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import uuid4

import pytest
from test_parallel_retrieval_sessions import _Factory, _FakeSession, _Keyword, _Query

from app.core.config import settings
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalResult
from app.domains.chat.services.parallel_retrieval_optimizer import (
    ParallelRetrievalBudget,
    ParallelRetrievalOptimizer,
)


class _Graph:
    def __init__(self, *, started: asyncio.Event | None = None, hang: bool = False) -> None:
        self.sessions: list[object] = []
        self.started = started
        self.hang = hang
        self.cancelled = False

    async def expand(self, *, session: object, **kwargs: object) -> GraphRetrievalResult:
        self.sessions.append(session)
        if self.started is not None:
            self.started.set()
        if self.hang:
            try:
                await asyncio.sleep(10)
            except asyncio.CancelledError:
                self.cancelled = True
                raise
        return GraphRetrievalResult(graph_context_enabled=True, graph_context_reason="no_entities")


class _WaitingQuery(_Query):
    """Vector search finishes only once the graph branch has started."""

    def __init__(self, started: asyncio.Event) -> None:
        self.started = started

    async def aretrieve_candidates(self, **kwargs: object) -> list[object]:
        await asyncio.wait_for(self.started.wait(), timeout=0.5)
        return []


class _CancelledQuery(_Query):
    async def embed_query(self, *, question: str) -> tuple[list[float], int]:
        await asyncio.sleep(0)
        raise asyncio.CancelledError


async def _execute(
    optimizer: ParallelRetrievalOptimizer,
    caller: object,
    graph: _Graph,
    *,
    query: Any = None,
    graph_enabled: bool = True,
) -> Any:
    return await optimizer.execute(
        session=caller,  # type: ignore[arg-type]
        organization_id=uuid4(),
        document_ids=None,
        queries=["Who owns Acme?"],
        query_retrieval_service=query or _Query(),
        keyword_retrieval_service=_Keyword(),  # type: ignore[arg-type]
        graph_retrieval_service=graph,  # type: ignore[arg-type]
        graph_enabled=graph_enabled,
        keyword_enabled=False,
        qdrant_client=None,
        top_k=3,
        exact_match_boost=1.5,
        budget=ParallelRetrievalBudget(max_parallel_calls=4, timeout_ms=2000, max_retry_attempts=0),
    )


async def test_graph_branch_runs_alongside_vector_search_on_its_own_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "graph_retrieval_concurrent", True)
    started = asyncio.Event()
    factory = _Factory()
    graph = _Graph(started=started)
    caller = _FakeSession()

    result = await _execute(
        ParallelRetrievalOptimizer(session_factory=factory),  # type: ignore[arg-type]
        caller,
        graph,
        query=_WaitingQuery(started),
    )

    # Vector search waited for the graph branch, so the two overlapped.
    vector = next(b for b in result.branch_records if b.branch_name == "vector_search")
    assert vector.succeeded
    assert graph.sessions == factory.sessions and graph.sessions[0] is not caller
    assert factory.sessions[0].closed and not caller.closed
    assert result.graph_result.graph_context_reason == "no_entities"


async def test_setting_off_keeps_the_callers_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "graph_retrieval_concurrent", False)
    factory = _Factory()
    graph = _Graph()
    caller = _FakeSession()
    await _execute(ParallelRetrievalOptimizer(session_factory=factory), caller, graph)  # type: ignore[arg-type]
    assert graph.sessions == [caller] and factory.sessions == []


async def test_disabled_graph_opens_no_session(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "graph_retrieval_concurrent", True)
    factory = _Factory()
    graph = _Graph()
    caller = _FakeSession()
    await _execute(
        ParallelRetrievalOptimizer(session_factory=factory),  # type: ignore[arg-type]
        caller,
        graph,
        graph_enabled=False,
    )
    assert graph.sessions == [caller] and factory.sessions == []


async def test_cancelled_retrieval_cancels_the_graph_task(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "graph_retrieval_concurrent", True)
    factory = _Factory()
    graph = _Graph(started=asyncio.Event(), hang=True)

    with pytest.raises(asyncio.CancelledError):
        await _execute(
            ParallelRetrievalOptimizer(session_factory=factory),  # type: ignore[arg-type]
            _FakeSession(),
            graph,
            query=_CancelledQuery(),
        )
    await asyncio.sleep(0)
    assert graph.cancelled and factory.sessions[0].closed


class _BrokenGraph(_Graph):
    async def expand(self, *, session: object, **kwargs: object) -> GraphRetrievalResult:
        self.sessions.append(session)
        raise RuntimeError("bolt://secret-host:7687 refused")


async def test_failed_graph_branch_degrades_and_closes_its_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "graph_retrieval_concurrent", True)
    factory = _Factory()
    graph = _BrokenGraph()
    result = await _execute(
        ParallelRetrievalOptimizer(session_factory=factory),  # type: ignore[arg-type]
        _FakeSession(),
        graph,
    )
    assert result.graph_result.graph_context_used is False
    assert result.graph_result.graph_context_reason == "RuntimeError"
    assert factory.sessions[0].closed
