"""Rerank result types and the order helpers shared by every reranker path.

Split out of ``rerank_service`` (1.2.0, R12-03) so the service keeps only the scoring
flow; ``rerank_service`` re-exports the types for existing imports.
"""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.core.config import settings
from app.domains.chat.services.aux_llm import AuxCallUsage

RerankFallbackBehavior = Literal["original", "disabled"]


@dataclass(frozen=True)
class RerankCandidate:
    key: str
    text: str
    similarity_score: float
    original_rank: int | None = None
    # Retrieval order when it is not the similarity (merged vector and keyword search).
    order_score: float | None = None

    @property
    def retrieval_score(self) -> float:
        return self.similarity_score if self.order_score is None else self.order_score


@dataclass(frozen=True)
class RerankedCandidate:
    key: str
    similarity_score: float
    original_rank: int
    rerank_score: float | None
    rerank_rank: int | None
    final_rank: int


@dataclass(frozen=True)
class RerankDiagnostics:
    enabled: bool
    provider_key: str | None
    model_name: str | None
    requested_count: int
    reranked_count: int
    selected_count: int
    batch_count: int
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    approximate_cost_usd: Decimal
    fallback_used: bool
    fallback_reason: str | None
    timeout_seconds: float | None
    batch_size: int
    max_input_candidates: int
    max_candidate_chars: int
    # Usage of every completed provider call, one entry per batch (R05-07).
    batch_usages: tuple[AuxCallUsage, ...] = ()
    # R12-03: the reranker adapter, candidates scored from the cache, and why reranking was
    # skipped without a failure (``score_gap``: the listwise early exit).
    adapter: str = "llm_listwise"
    cache_hits: int = 0
    skipped_reason: str | None = None


@dataclass(frozen=True)
class RerankResult:
    candidates: list[RerankedCandidate]
    diagnostics: RerankDiagnostics


@dataclass(frozen=True)
class RerankSettings:
    enabled: bool = False
    provider_key: str | None = None
    model_name: str | None = None
    timeout_seconds: float | None = None
    batch_size: int | None = None
    max_input_candidates: int | None = None
    max_candidate_chars: int | None = None
    fallback_behavior: RerankFallbackBehavior = "original"


def clamp_score(value: float) -> float:
    """``value`` within ``[0, 1]``."""
    if value < 0.0:
        return 0.0
    if value > 1.0:
        return 1.0
    return value


def sorted_original(candidates: list[RerankCandidate]) -> list[RerankCandidate]:
    """Candidates in retrieval order: score, then original rank, then key."""
    return sorted(
        candidates,
        key=lambda candidate: (
            -candidate.retrieval_score,
            candidate.original_rank or 0,
            candidate.key,
        ),
    )


def fallback_result(
    *,
    candidates: list[RerankCandidate],
    final_top_k: int,
    diagnostics: RerankDiagnostics,
) -> RerankResult:
    """The top ``final_top_k`` candidates in retrieval order, without rerank scores."""
    selected = [
        RerankedCandidate(
            key=candidate.key,
            similarity_score=clamp_score(candidate.similarity_score),
            original_rank=candidate.original_rank or index,
            rerank_score=None,
            rerank_rank=None,
            final_rank=index,
        )
        for index, candidate in enumerate(sorted_original(candidates)[:final_top_k], start=1)
    ]
    return RerankResult(candidates=selected, diagnostics=diagnostics)


def score_gap_exit(candidates: list[RerankCandidate]) -> bool:
    """R12-03: the top two retrieval scores are far enough apart to skip the LLM calls.

    The scores are on the scale retrieval produced: cosine similarity for vector search,
    reciprocal-rank-fusion values under hybrid retrieval, so the gap is tuned per scale.
    """
    gap = settings.rerank_llm_early_exit_score_gap
    if gap <= 0 or len(candidates) < 2:
        return False
    return candidates[0].retrieval_score - candidates[1].retrieval_score >= gap


def ranked(
    candidates: list[RerankCandidate], scores: dict[str, float], final_top_k: int
) -> list[RerankedCandidate]:
    """Candidates by rerank score, then retrieval score, original rank, and key."""
    ordered = sorted(
        candidates,
        key=lambda candidate: (
            -scores.get(candidate.key, 0.0),
            -candidate.retrieval_score,
            candidate.original_rank or 0,
            candidate.key,
        ),
    )[:final_top_k]
    return [
        RerankedCandidate(
            key=candidate.key,
            similarity_score=clamp_score(candidate.similarity_score),
            original_rank=candidate.original_rank or index,
            rerank_score=clamp_score(scores.get(candidate.key, 0.0)),
            rerank_rank=index,
            final_rank=index,
        )
        for index, candidate in enumerate(ordered, start=1)
    ]
