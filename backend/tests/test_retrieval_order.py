"""Fused order, any-word keyword search, and repeated text of retrieved chunks."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.dialects import postgresql

from app.application.chat.pipeline.controls import _rerank_chunks
from app.application.chat.pipeline.stages._packing import drop_repeated_evidence
from app.core.config import settings
from app.domains.chat.services.confidence_calibration import _to_confidence_signals
from app.domains.chat.services.context_packer_service import (
    ContextPackerConfig,
    ContextPackerService,
)
from app.domains.chat.services.keyword_retrieval_service import KeywordRetrievalService
from app.domains.chat.services.keyword_search_query import (
    KeywordSearchPlan,
    build_keyword_search_statement,
)
from app.domains.chat.services.near_duplicates import collapse_near_duplicates, drop_repeated_text
from app.domains.chat.services.rerank_results import RerankCandidate, sorted_original
from app.domains.chat.services.retrieved_chunk import (
    RetrievedChunk,
    _merge_retrieved_chunks,
    rescored,
    retrieval_order,
)
from app.domains.chat.services.table_retrieval_service import TableRetrievalService

DOCUMENT = uuid4()


def _chunk(text: str = "text", similarity: float = 0.5, **values: Any) -> RetrievedChunk:
    return RetrievedChunk(
        **{
            "document_id": DOCUMENT,
            "chunk_id": uuid4(),
            "filename": "a.pdf",
            "page_number": 1,
            "text": text,
            "similarity_score": similarity,
            **values,
        }
    )


def _keyword(hybrid: float = 1 / 61, **values: Any) -> RetrievedChunk:
    return _chunk(
        "keyword", 0.0, hybrid_score=hybrid, retrieval_source="keyword", keyword_score=0.2, **values
    )


def test_fused_score_orders_a_merged_search() -> None:
    first, second = _keyword(), _chunk("vector", 0.9, hybrid_score=1 / 62)
    assert sorted([second, first], key=retrieval_order, reverse=True) == [first, second]
    assert retrieval_order(_chunk(similarity=0.4)) == (0.4, 0.4)


def test_rescoring_moves_similarity_and_fused_score() -> None:
    lowered = rescored(_chunk(similarity=0.8, hybrid_score=0.01), lambda score: score * 0.5)
    assert (lowered.similarity_score, lowered.hybrid_score) == (0.4, pytest.approx(0.005))
    assert rescored(_chunk(similarity=0.8), lambda score: score * 0.5).hybrid_score is None


def test_graph_merge_keeps_the_fused_score() -> None:
    chunk = _keyword()
    graph = _chunk("keyword", 0.7, chunk_id=chunk.chunk_id, graph_score=0.7, graph_hops=1)
    (merged,) = _merge_retrieved_chunks([chunk], [graph])
    assert (merged.hybrid_score, merged.keyword_score) == (chunk.hybrid_score, 0.2)


def test_table_boost_moves_the_fused_score() -> None:
    table = _chunk("| a |", 0.4, hybrid_score=0.01, chunk_type="table")
    (boosted,), _result = TableRetrievalService().apply_table_boost(
        chunks=[table], query="total price table", boost_multiplier=2.0
    )
    assert (boosted.similarity_score, boosted.hybrid_score) == (0.8, 0.02)


@pytest.mark.asyncio
async def test_retrieval_order_is_kept_without_reranking() -> None:
    chunks = [_keyword(original_rank=1), _chunk(similarity=0.9, hybrid_score=0.01, original_rank=2)]
    selected, _result = await _rerank_chunks(query="q", chunks=chunks, enabled=False, final_top_k=2)
    assert [chunk.chunk_id for chunk in selected] == [chunk.chunk_id for chunk in chunks]
    by_similarity = [RerankCandidate("a", "", 0.1), RerankCandidate("b", "", 0.2)]
    assert [item.key for item in sorted_original(by_similarity)] == ["b", "a"]


def test_unmeasured_similarity_does_not_lower_confidence() -> None:
    keyword, vector = _keyword(), _chunk(similarity=0.8)
    signals = _to_confidence_signals(chunks=[keyword, vector], rerank_applied=False)
    assert [signal.similarity_score for signal in signals] == [0.8]
    assert len(_to_confidence_signals(chunks=[keyword], rerank_applied=False)) == 1


def test_packing_keeps_the_rank_of_a_keyword_only_chunk() -> None:
    chunks = [_chunk(similarity=0.8), _keyword(), _chunk("far", 0.3), _chunk("no", 0.1)]
    config = ContextPackerConfig(enabled=True, min_relevance_score=0.2)
    assert ContextPackerService().pack(chunks=chunks, config=config).selected == chunks[:3]
    only = [_keyword()]
    assert ContextPackerService().pack(chunks=only, config=config).selected == only


def test_repeated_text_is_dropped_only_inside_one_document() -> None:
    long = _chunk("Fees\nThe fee is 30 EUR per  month. Paid early.")
    part = _chunk("The fee is 30 EUR per month.")
    changed = _chunk("The fee is 35 EUR per month.")
    elsewhere = _chunk("The fee is 30 EUR per month.", document_id=uuid4())
    equal = _chunk("The fee is 35 EUR per month.")
    result = drop_repeated_text([part, long, changed, elsewhere, equal])
    assert result.chunks == [long, changed, elsewhere]
    assert result.collapsed_count == 2


def test_stage_drops_repeated_evidence() -> None:
    long, part = _chunk("one two three"), _chunk("two three")
    ctx: Any = SimpleNamespace(retrieval=SimpleNamespace(selected_chunks=[long, part]))
    drop_repeated_evidence(ctx)
    assert ctx.retrieval.selected_chunks == [long]
    drop_repeated_evidence(ctx)
    assert ctx.retrieval.selected_chunks == [long]


def _sql(any_word: bool, organization_id: UUID) -> str:
    statement = build_keyword_search_statement(
        plan=KeywordSearchPlan(True, True, 10, "german", any_word=any_word),
        query="frist kündigung",
        organization_id=organization_id,
        document_ids=[DOCUMENT],
        top_k=5,
        index_version=None,
        index_versions=["v1"],
    )
    dialect = postgresql.dialect()  # type: ignore[no-untyped-call]
    return str(statement.compile(dialect=dialect))


def test_any_word_search_keeps_every_filter() -> None:
    strict, relaxed = _sql(False, uuid4()), _sql(True, uuid4())
    assert "AS TSQUERY" not in strict and "AS TSQUERY" in relaxed
    for part in ("document_chunks.organization_id =", "documents.status", "LIMIT"):
        assert part in strict and part in relaxed


class _Session:
    def __init__(self, *results: list[dict[str, Any]]) -> None:
        self.results = list(results)

    async def execute(self, _statement: Any) -> Any:
        rows = self.results.pop(0)
        return SimpleNamespace(mappings=lambda: SimpleNamespace(all=lambda: rows))


def _row(organization_id: UUID, text: str) -> dict[str, Any]:
    return {
        "chunk_id": uuid4(),
        "document_id": DOCUMENT,
        "text": text,
        "page_number": 1,
        "section_path": None,
        "chunk_level": 0,
        "parent_chunk_id": None,
        "chunk_organization_id": organization_id,
        "parent_text": None,
        "filename": "a.pdf",
        "document_organization_id": organization_id,
        "rank_score": 0.1,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(("enabled", "expected"), [(True, ["all", "some"]), (False, ["all"])])
async def test_any_word_search_fills_after_the_complete_matches(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, expected: list[str]
) -> None:
    monkeypatch.setattr(settings, "keyword_search_tenant_column", "on")
    monkeypatch.setattr(settings, "keyword_search_any_word_fallback", enabled)
    organization_id = uuid4()
    complete = _row(organization_id, "all")
    others = [complete, _row(organization_id, "some"), _row(uuid4(), "foreign")]
    result = await KeywordRetrievalService().search_chunks(
        session=_Session([complete], others),  # type: ignore[arg-type]
        query="notice period",
        organization_id=organization_id,
        document_ids=None,
        top_k=5,
    )
    assert [candidate.text for candidate in result.candidates] == expected


def test_the_first_of_equal_hashes_stays() -> None:
    best, copy, unknown = _chunk(similarity=0.9), _chunk(similarity=0.5), _chunk()
    hashes = {best.chunk_id: "h", copy.chunk_id: "h"}
    result = collapse_near_duplicates([best, copy, unknown], hashes)
    assert result.chunks == [best, unknown]
