from __future__ import annotations

import os
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest

os.environ.setdefault("ENVIRONMENT", "test")
os.environ.setdefault("API_BASE_URL", "http://localhost:8000")
os.environ.setdefault("FRONTEND_BASE_URL", "http://localhost:3000")
os.environ.setdefault(
    "DATABASE_URL", "postgresql+asyncpg://postgres:postgres@localhost:5432/rag_app"
)
os.environ.setdefault("QDRANT_URL", "http://localhost:6333")
os.environ.setdefault("QDRANT_COLLECTION", "documents")
os.environ.setdefault("OBJECT_STORAGE_ENDPOINT", "http://localhost:9000")
os.environ.setdefault("OBJECT_STORAGE_ACCESS_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_SECRET_KEY", "storageadmin")
os.environ.setdefault("OBJECT_STORAGE_BUCKET", "documents")
os.environ.setdefault("RABBITMQ_URL", "amqp://admin:admin123@localhost:5672//")
os.environ.setdefault("REDIS_URL", "redis://localhost:6379/0")
os.environ.setdefault("OPENAI_API_KEY", "sk-test")
os.environ.setdefault("AUTH_PROVIDER", "app")
os.environ.setdefault("APP_AUTH_SECRET", "test-secret")

from app.application.chat.pipeline.stages import _tree_search as stage
from app.core.config import settings


def _llm(answer: str) -> Any:
    return SimpleNamespace(
        answer=answer,
        citations=[],
        model_name="m",
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=2,
        approximate_cost_usd=0.0,
        latency_ms=5,
        retry_count=0,
        used_fallback_parser=False,
        provider_key="p",
        fallback_used=False,
        fallback_from=None,
        fallback_to=None,
        fallback_reason=None,
        source_marks=None,
    )


def _ctx(select_result: Any) -> Any:
    tree = SimpleNamespace(
        score_candidate=lambda *, candidate, **_k: SimpleNamespace(strategy=candidate.strategy),
        select_candidate=lambda scores, *, min_selected_score: select_result(scores),
    )
    citation_service = SimpleNamespace(
        build_citations=lambda **_k: SimpleNamespace(
            citations=[], validation_score=1.0, invalid_chunk_id_count=0, marker_numbers=(None,)
        )
    )
    return SimpleNamespace(
        question="q",
        request=SimpleNamespace(organization_id=uuid4()),
        sessions=SimpleNamespace(short=lambda: nullcontext(None)),
        retrieval=SimpleNamespace(
            freshness_trust_map={},
            freshness_stale_ids=set(),
            freshness_stale_count=0,
            ocr_quality_map={},
            conflict_detection_result=None,
            graph_context_result=SimpleNamespace(graph_context_used=False),
        ),
        generation=SimpleNamespace(),
        verification=SimpleNamespace(confidence_signals=None, citation_validation_failed=False),
        deps=SimpleNamespace(tree_search_service=tree, citation_service=citation_service),
    )


@pytest.fixture
def stubbed(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    applied: list[str] = []
    monkeypatch.setattr(stage, "_build_conflict_context", lambda _r: None)
    monkeypatch.setattr(stage, "_compute_freshness_multiplier", lambda *_a: 1.0)
    monkeypatch.setattr(stage, "_compute_ocr_quality_multiplier", lambda _c: 1.0)
    monkeypatch.setattr(stage, "_compute_conflict_multiplier", lambda _r: 1.0)
    monkeypatch.setattr(stage, "log_citation_validation", lambda *_a: None)
    monkeypatch.setattr(
        stage, "apply_llm_result", lambda _ctx, result, stage: applied.append(result.answer)
    )
    return applied


def _draft(strategy: str, answer: str) -> Any:
    return SimpleNamespace(strategy=strategy, llm_result=_llm(answer))


@pytest.mark.asyncio
async def test_no_candidate_selected_leaves_the_single_grounded_call_to_run(
    stubbed: list[str],
) -> None:
    ctx = _ctx(lambda scores: SimpleNamespace(selected_candidate=None, accepted=False))
    assert await stage._select_and_apply(ctx, [_draft("direct", "A")], []) is None
    assert stubbed == []


@pytest.mark.asyncio
async def test_selection_without_a_matching_evaluation_falls_back_to_the_first_candidate(
    stubbed: list[str],
) -> None:
    ctx = _ctx(
        lambda scores: SimpleNamespace(
            selected_candidate=SimpleNamespace(strategy="other"), accepted=True
        )
    )
    result = await stage._select_and_apply(ctx, [_draft("direct", "First answer [1]")], [])
    assert result is not None and result.answer == "First answer [1]"
    assert stubbed == ["First answer [1]"]
    # The marker of a citation that was dropped is removed.
    assert ctx.generation.answer == "First answer"
    assert ctx.verification.citation_validation_failed is False


@pytest.mark.asyncio
async def test_rejected_selection_becomes_a_not_found_answer(stubbed: list[str]) -> None:
    ctx = _ctx(
        lambda scores: SimpleNamespace(
            selected_candidate=SimpleNamespace(strategy="direct"), accepted=False
        )
    )
    best = await stage._select_and_apply(ctx, [_draft("direct", "Shaky answer")], [])
    assert best is not None and best.answer == "Shaky answer"
    assert ctx.generation.not_found is True
    assert ctx.generation.answer == stage.NOT_FOUND_ANSWER
    assert ctx.generation.citations == []
    assert stubbed == [""]


@pytest.mark.asyncio
async def test_a_selection_with_nothing_to_apply_returns_none(stubbed: list[str]) -> None:
    ctx = _ctx(
        lambda scores: SimpleNamespace(
            selected_candidate=SimpleNamespace(strategy="direct"), accepted=True
        )
    )
    assert await stage._select_and_apply(ctx, [], []) is None
    assert stubbed == []


@pytest.mark.asyncio
async def test_tree_search_does_nothing_when_the_run_produced_no_candidates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[str] = []

    async def start_drafting(_ctx: Any, mode: str) -> None:
        started.append(mode)

    async def run_with_budget(_ctx: Any, _stage: str, _call: Any, **_k: Any) -> Any:
        value = SimpleNamespace(latency_ms=12, candidate_count=0, candidates=[])
        return SimpleNamespace(completed=True, value=value)

    monkeypatch.setattr(stage, "gate_for", lambda _c: SimpleNamespace(allowed=lambda _n: True))
    monkeypatch.setattr(stage, "start_drafting", start_drafting)
    monkeypatch.setattr(stage, "context_chunks", lambda _c: [])
    monkeypatch.setattr(stage, "run_with_budget", run_with_budget)
    monkeypatch.setattr(settings, "tree_search_min_context_chunks", 1)
    ctx = SimpleNamespace(
        request=SimpleNamespace(payload=SimpleNamespace(question="Is this allowed?")),
        retrieval=SimpleNamespace(selected_chunks=[object()]),
        config=SimpleNamespace(planner_result=SimpleNamespace(high_risk=True)),
        latencies_ms={},
        deps=SimpleNamespace(tree_search_service=SimpleNamespace()),
    )
    await stage.run_tree_search(ctx)  # type: ignore[arg-type]
    assert started == ["buffered"]
    assert ctx.latencies_ms == {"tree_search": 12}
