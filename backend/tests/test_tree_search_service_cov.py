from __future__ import annotations

from decimal import Decimal
from typing import Any

import pytest

from app.core.config import settings
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services.citation_service import CitationContextChunk
from app.domains.chat.services.llm_service import LLMAnswerResult
from app.domains.chat.services.tree_search_service import TreeSearchService


def result(tokens: int = 10, cost: str = "0.01") -> LLMAnswerResult:
    return LLMAnswerResult(
        answer="A",
        not_found=False,
        citations=[],
        model_name="m",
        prompt_tokens=1,
        completion_tokens=1,
        total_tokens=tokens,
        approximate_cost_usd=Decimal(cost),
        latency_ms=1,
        retry_count=0,
        used_fallback_parser=False,
        provider_key="openai",
        fallback_used=False,
    )


class FakeLLM:
    def __init__(self, *items: LLMAnswerResult | Exception) -> None:
        self.items = list(items)
        self.calls = 0

    async def generate_answer(self, *, prompt: str, resolved_profile: Any = None) -> Any:
        self.calls += 1
        item = self.items.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def chunk() -> CitationContextChunk:
    return CitationContextChunk(
        document_id="11111111-1111-1111-1111-111111111111",
        chunk_id="aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa",
        filename="p.pdf",
        page_number=1,
        text="Text",
        similarity_score=0.9,
        original_rank=1,
        rerank_score=0.9,
        rerank_rank=1,
        final_rank=1,
    )


def svc(llm: FakeLLM) -> TreeSearchService:
    return TreeSearchService(llm_service=llm)  # type: ignore[arg-type]


async def generate(
    service: TreeSearchService, chunks: list[CitationContextChunk], **kw: Any
) -> Any:
    return await service.generate_candidates(
        question="q", context_chunks=chunks, not_found_answer="nf", **kw
    )


@pytest.mark.asyncio
async def test_no_context_chunks_fails_immediately() -> None:
    llm = FakeLLM()
    out = await generate(svc(llm), [])
    assert out.failed is True and out.candidates == [] and out.latency_ms == 0
    assert out.candidate_count == 0 and llm.calls == 0


@pytest.mark.asyncio
async def test_without_timeout_budget_runs_all_strategies(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "tree_search_timeout_seconds", None)
    monkeypatch.setattr(settings, "tree_search_max_total_tokens", None)
    monkeypatch.setattr(settings, "tree_search_max_total_cost_usd", 100)
    llm = FakeLLM(result(), result(), result())
    out = await generate(svc(llm), [chunk()], max_candidates=3)
    assert out.candidate_count == 3 and out.failed is False
    assert [c.strategy for c in out.candidates] == [
        "conservative",
        "balanced",
        "alternative_interpretation",
    ]
    assert out.total_tokens == 30 and out.total_cost_usd == Decimal("0.03")


@pytest.mark.asyncio
async def test_exhausted_budget_before_first_call_times_out() -> None:
    llm = FakeLLM()
    out = await generate(svc(llm), [chunk()], timeout_seconds=0)
    assert out.timeout_hit is True and out.failed is True and llm.calls == 0


@pytest.mark.asyncio
async def test_failed_strategy_is_skipped_and_later_one_used() -> None:
    llm = FakeLLM(RuntimeError("boom"), result())
    out = await generate(svc(llm), [chunk()], max_candidates=2, timeout_seconds=30)
    assert out.candidate_count == 1
    assert out.candidates[0].strategy == "balanced"
    all_failed = await generate(
        svc(FakeLLM(RuntimeError("a"), RuntimeError("b"))), [chunk()], max_candidates=2
    )
    assert all_failed.failed is True and all_failed.candidate_count == 0


@pytest.mark.xfail(
    strict=True,
    reason="tree_search_service.py ~L267: overall_failed is set when the first strategy "
    "raises and never cleared after a later strategy produced a candidate",
)
@pytest.mark.asyncio
async def test_result_is_not_failed_when_a_later_strategy_succeeds() -> None:
    llm = FakeLLM(RuntimeError("boom"), result())
    out = await generate(svc(llm), [chunk()], max_candidates=2, timeout_seconds=30)
    assert out.candidate_count == 1
    assert out.failed is False


@pytest.mark.asyncio
async def test_token_limit_stops_generation() -> None:
    llm = FakeLLM(result(tokens=500), result(tokens=500))
    out = await generate(svc(llm), [chunk()], max_total_tokens=400, timeout_seconds=30)
    assert out.token_limit_hit is True and out.candidate_count == 1 and llm.calls == 1


@pytest.mark.asyncio
async def test_select_candidate_with_no_candidates() -> None:
    selection = TreeSearchService.select_candidate([])
    assert selection.selected_candidate is None
    assert selection.accepted is False and selection.selection_reason == "no_candidates"


def citation(**kw: Any) -> ChatCitationResponse:
    kw.setdefault("source_trust_status", "trusted")
    return ChatCitationResponse(
        document_id="d",
        chunk_id="c",
        filename="f.pdf",
        page_number=1,
        text_snippet="s",
        **kw,
    )


def test_source_trust_score_penalties() -> None:
    score = TreeSearchService._source_trust_score
    assert score([]) == 0.5
    assert score([citation()]) == 1.0
    assert score([citation(doc_deprecated_warning=True)]) == 0.55
    assert score([citation(doc_draft_warning=True)]) == 0.55
    assert score([citation(doc_unreviewed_warning=True)]) == 0.6
    assert score([citation(doc_is_excluded_status=True)]) == 0.3
    assert score([citation(doc_stale_warning=True)]) == 0.45
    assert score([citation(doc_expired_warning=True, doc_unreviewed_warning=True)]) == 0.45
    assert score([citation(), citation(doc_is_excluded_status=True)]) == 0.65
    # Freshness caps the trust score.
    assert score([citation(freshness_state="stale")]) == 0.6
    assert score([citation(source_trust_status="unknown")]) == 0.62
