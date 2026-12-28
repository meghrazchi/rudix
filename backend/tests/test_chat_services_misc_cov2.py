"""Small remaining branches of chat services (coverage round 2)."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.domains.chat.schemas.chat import ChatCitationResponse
from app.domains.chat.services import citation_enrichment as ce
from app.domains.chat.services import confidence_calibration as cc
from app.domains.chat.services import conflict_detection_service as cds
from app.domains.chat.services import language_service as ls
from app.domains.chat.services import trust_records as tr
from app.domains.chat.services.answer_critic_service import AnswerCriticService
from app.domains.chat.services.context_packer_service import (
    ContextPackerConfig,
    ContextPackerService,
)
from app.domains.chat.services.graph_retrieval_service import GraphRetrievalResult
from app.domains.chat.services.parallel_retrieval_optimizer import (
    ParallelRetrievalBudget,
    ParallelRetrievalOptimizer,
)
from app.domains.chat.services.table_retrieval_service import TableRetrievalService


def citation(**kw: Any) -> ChatCitationResponse:
    base: dict[str, Any] = {
        "document_id": "d1",
        "chunk_id": "c1",
        "filename": "f.pdf",
        "page_number": 1,
        "text_snippet": "snippet",
    }
    base.update(kw)
    return ChatCitationResponse(**base)


# ---------------------------------------------------------------- conflict service


def test_conflict_output_validators_coerce_bad_shapes() -> None:
    out = cds._ConflictDetectorOutput.model_validate(
        {
            "agreement_level": " NONSENSE ",
            "conflict_pairs": "not-a-list",
            "preferred_doc_labels": "not-a-list",
        }
    )
    assert out.agreement_level == "full"
    assert out.conflict_pairs == [] and out.preferred_doc_labels == []
    pairs = [{"doc_a": "A", "doc_b": "B"}] * 25
    labels = [" A ", "", "B" * 40]
    capped = cds._ConflictDetectorOutput.model_validate(
        {"agreement_level": "partial", "conflict_pairs": pairs, "preferred_doc_labels": labels}
    )
    # Without a level nothing was compared: invalid, never read as "the sources agree".
    with pytest.raises(ValidationError):
        cds._ConflictDetectorOutput.model_validate({"conflict_pairs": pairs})
    assert len(capped.conflict_pairs) <= 20
    assert capped.preferred_doc_labels == ["A", "B" * 16]
    assert cds._ConflictPairOutput.model_validate({"severity": "weird"}).severity == "medium"


def test_preferred_documents_rank_by_trust_then_llm_hint() -> None:
    resolve = cds.ConflictDetectionService._resolve_preferred_doc_ids
    assert resolve([], {}, [], {}) == []
    trust = {"a": "mystery", "b": "mystery", "c": "verified"}
    # An unknown trust status ranks last, so the verified document wins alone.
    assert resolve(["a", "b", "c"], trust, [], {}) == ["c"]
    # Equal trust keeps every document, the LLM-preferred one first.
    assert resolve(["a", "b"], trust, ["B"], {"B": "b"}) == ["b", "a"]


# ------------------------------------------------------------------ context packer


class Chunk:
    def __init__(self, text: str, score: float) -> None:
        self.chunk_id = uuid4()
        self.document_id = uuid4()
        self.text = text
        self.similarity_score = score
        self.rerank_score = None
        self.chunk_type = "text"
        self.retrieval_source = "vector"
        self.graph_score = None
        self.graph_hops = 0
        self.chunk_level = 0


def test_hard_budget_rejects_the_overrun_chunk_and_everything_after_it() -> None:
    fits, overrun, later_a, later_b = (
        Chunk("a" * 100, 0.95),
        Chunk("b" * 100, 0.9),
        Chunk("c" * 8, 0.85),
        Chunk("d" * 8, 0.8),
    )
    result = ContextPackerService().pack(
        chunks=[fits, overrun, later_a, later_b],
        config=ContextPackerConfig(
            enabled=True,
            strategy="strict",
            budget_max_tokens=30,
            min_relevance_score=0.0,
            reject_weak_ocr=True,
            reject_stale_superseded=True,
            require_citations=True,
            not_found_min_chunks=1,
        ),
    )
    assert [c.chunk_id for c in result.selected] == [fits.chunk_id]
    assert result.rejected_token_budget == 3
    rejected_ids = {r.chunk_id for r in result.rejected if r.reason == "token_budget"}
    assert rejected_ids == {str(overrun.chunk_id), str(later_a.chunk_id), str(later_b.chunk_id)}


# ------------------------------------------------------------------- trust records


def test_verifier_citations_skip_incomplete_citations() -> None:
    complete = citation(score=0.4, similarity_score=0.3, text_snippet="x" * 500)
    out = tr._build_verifier_citations([citation(document_id=""), citation(chunk_id=""), complete])
    assert len(out) == 1
    assert out[0].document_id == "d1" and out[0].score == 0.4
    assert len(out[0].text_snippet) == 400


def test_claim_support_records_and_rerank_range() -> None:
    assert tr._build_claim_support_records(grounded_verifier_result=None) == []
    claim = SimpleNamespace(
        claim_text="Leave is 20 days",
        support_status="supported",
        support_score=0.9,
        evidence_match_score=1.0,
        source_quality_score=0.8,
        rerank_score=0.7,
        chunk_coverage_score=0.5,
        citation_indices=[1, 2],
    )
    records = tr._build_claim_support_records(
        grounded_verifier_result=SimpleNamespace(claims=[claim, claim])  # type: ignore[arg-type]
    )
    assert [r.claim_index for r in records] == [1, 2]
    assert records[0].citation_indices == [1, 2]
    scored = [SimpleNamespace(rerank_score=0.2), SimpleNamespace(rerank_score=None)]
    assert tr._build_rerank_score_range([*scored, SimpleNamespace(rerank_score=0.9)]) == (  # type: ignore[arg-type]
        0.2,
        0.9,
    )
    assert tr._build_rerank_score_range(scored[1:]) == (None, None)  # type: ignore[arg-type]
    assert tr._build_rerank_score_range([]) == (None, None)


# ------------------------------------------------------------- citation enrichment


def test_citation_enrichers_pass_through_without_metadata() -> None:
    c = citation()
    assert ce._with_freshness(c, {}, frozenset()) is c
    assert ce._with_provenance(c, None) is c
    assert ce._with_ocr_quality(c, {}) is c
    assert ce._with_ocr_quality(c, {"other": "high"}) is c


# ---------------------------------------------------------- confidence calibration


def test_confidence_category_and_freshness_multiplier(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "confidence_high_threshold", 0.8)
    monkeypatch.setattr(settings, "confidence_medium_threshold", 0.5)
    assert cc._confidence_category_from_score(None) is None
    assert cc._confidence_category_from_score(0.9) == "high"
    assert cc._confidence_category_from_score(0.6) == "medium"
    assert cc._confidence_category_from_score(0.1) == "low"
    assert cc._compute_freshness_multiplier(0, 4) == 1.0
    assert cc._compute_freshness_multiplier(2, 0) == 1.0
    monkeypatch.setattr(settings, "confidence_freshness_stale_penalty", 1.0)
    assert cc._compute_freshness_multiplier(4, 4) == 0.70


def test_confidence_chunk_signals_follow_rerank_flag() -> None:
    chunks = [SimpleNamespace(similarity_score=0.6, rerank_score=0.9, retrieval_source="vector")]
    with_rerank = cc._to_confidence_signals(chunks=chunks, rerank_applied=True)  # type: ignore[arg-type]
    without = cc._to_confidence_signals(chunks=chunks, rerank_applied=False)  # type: ignore[arg-type]
    assert (with_rerank[0].similarity_score, with_rerank[0].rerank_score) == (0.6, 0.9)
    assert without[0].rerank_score is None


# ------------------------------------------------------------------ table retrieval


@dataclass(frozen=True)
class DataChunk:
    chunk_type: str
    similarity_score: float


def test_table_boost_keeps_chunks_it_cannot_copy() -> None:
    opaque = SimpleNamespace(chunk_type="table", similarity_score=0.5)
    boostable = DataChunk(chunk_type="table", similarity_score=0.5)
    text = DataChunk(chunk_type="text", similarity_score=0.5)
    updated, meta = TableRetrievalService().apply_table_boost(
        chunks=[opaque, boostable, text],
        query="show the table of totals by column",
        boost_multiplier=2.0,
    )
    assert updated[0] is opaque and opaque.similarity_score == 0.5
    assert updated[1].similarity_score == 1.0 and updated[2] is text
    assert meta.boosted_count == 1 and meta.table_chunk_count == 2 and meta.boost_applied


# --------------------------------------------------------------------- critic


def test_critic_falls_back_to_a_neutral_result_on_internal_errors() -> None:
    result = AnswerCriticService().evaluate(
        not_found=False,
        selected_chunk_count=1,
        citation_count=1,
        gv_applied=True,
        gv_unsupported_count="boom",  # type: ignore[arg-type]
    )
    assert result.warnings == [] and result.requires_refiner is False


# --------------------------------------------------------------------- language


def test_language_helpers_handle_unknown_scripts_and_codes() -> None:
    assert ls.detect_language("这是一个中文句子") is None
    assert (
        ls.resolve_answer_language(mode="klingon", detected_language="en", workspace_default="en")
        is None
    )
    assert (
        ls.resolve_answer_language(mode="de", detected_language=None, workspace_default="en")
        == "de"
    )
    assert ls.language_display_name("xx") == "XX"


# ------------------------------------------------------------ parallel retrieval


def test_plan_stops_admitting_queries_at_the_token_and_cost_budgets() -> None:
    queries = ["a" * 40, "b" * 40, "c" * 40]
    plan = ParallelRetrievalOptimizer.build_plan(
        queries=queries,
        keyword_enabled=True,
        graph_enabled=False,
        budget=ParallelRetrievalBudget(max_total_tokens=15),
    )
    assert plan.admitted_queries == queries[:1]
    by_cost = ParallelRetrievalOptimizer.build_plan(
        queries=queries,
        keyword_enabled=False,
        graph_enabled=True,
        budget=ParallelRetrievalBudget(max_total_cost_usd=Decimal("0")),
    )
    assert by_cost.admitted_queries == queries[:1]
    unbounded = ParallelRetrievalOptimizer.build_plan(
        queries=queries,
        keyword_enabled=False,
        graph_enabled=False,
        budget=ParallelRetrievalBudget(),
    )
    assert unbounded.admitted_queries == queries


@pytest.mark.asyncio
async def test_embedding_failure_yields_a_failed_branch_record() -> None:
    async def embed(query: str) -> tuple[list[float], int]:
        raise ValueError("embedding provider down")

    async def expand(**_: Any) -> GraphRetrievalResult:
        return GraphRetrievalResult()

    out = await ParallelRetrievalOptimizer(session_factory=MagicMock()).execute(
        session=MagicMock(),
        organization_id=uuid4(),
        document_ids=None,
        queries=["what is the leave policy"],
        query_retrieval_service=MagicMock(),
        keyword_retrieval_service=MagicMock(),
        graph_retrieval_service=SimpleNamespace(expand=expand),  # type: ignore[arg-type]
        graph_enabled=False,
        keyword_enabled=False,
        qdrant_client=None,
        top_k=3,
        exact_match_boost=1.0,
        budget=ParallelRetrievalBudget(max_retry_attempts=0),
        embed_query=embed,
    )
    (record,) = out.query_records
    assert record.query_vector is None and record.vector_candidates == []
    assert record.embedding_prompt_tokens == 0
    assert [(b.branch_name, b.succeeded) for b in record.branches] == [("embedding", False)]
    assert out.total_embedding_prompt_tokens == 0
