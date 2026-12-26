"""Retrieval metrics against all expected sources of a question (R18-05).

A retrieved chunk matches an expected source when the source names a chunk and the chunk id is
equal, or else when the document (if the source names one) and the page (if it names one) are
equal. Chunk ids only mean the same thing in the stored index: for a re-ingested comparison
target (an evaluation index) they differ, so there sources are matched by document and page and
a source that names only a chunk is left out (``comparable_sources``). A question without
usable expected sources has no retrieval metrics (``None``, never zero).

- ``hit_rate_at_k``: 1 when any of the first k chunks matches a source.
- ``mrr``: reciprocal rank of the first match within the first k chunks (MRR@k), 0 if none.
- ``recall_at_k``: share of expected sources matched by the first k chunks.
- ``precision_at_k``: matching chunks among the first k, divided by k (a short list is
  penalized, the standard P@k); 0 for an empty retrieval.
- ``ndcg_at_k``: binary gain, a chunk gains 1 only when it matches a source no earlier chunk
  matched. The ideal list has one gain per source that is not implied by a more specific one
  (a chunk matching ``doc A page 3`` also matches ``doc A``), at most k.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.evaluations.question_rules import ExpectedSource


@dataclass(frozen=True)
class RetrievedRef:
    """The identity of one retrieved or cited chunk."""

    document_id: str | None = None
    chunk_id: str | None = None
    page_number: int | None = None


@dataclass(frozen=True)
class RetrievalMetrics:
    hit_rate_at_k: float | None
    mrr: float | None
    recall_at_k: float | None
    precision_at_k: float | None
    ndcg_at_k: float | None


def source_matches(source: ExpectedSource, ref: RetrievedRef) -> bool:
    if source.chunk_id is not None:
        return ref.chunk_id is not None and ref.chunk_id == source.chunk_id
    if source.document_id is not None and ref.document_id != str(source.document_id):
        return False
    if source.page_number is not None and ref.page_number != source.page_number:
        return False
    return source.document_id is not None or source.page_number is not None


def comparable_sources(
    sources: Sequence[ExpectedSource], *, chunk_ids_comparable: bool
) -> list[ExpectedSource]:
    """The sources a run can score: all, or (evaluation index) without chunk ids."""
    if chunk_ids_comparable:
        return list(sources)
    stripped = [
        ExpectedSource(document_id=s.document_id, page_number=s.page_number) for s in sources
    ]
    return [s for s in stripped if s.document_id is not None or s.page_number is not None]


def _implies(specific: ExpectedSource, general: ExpectedSource) -> bool:
    """Every chunk matching ``specific`` also matches ``general``."""
    if general.chunk_id is not None:
        return specific.chunk_id == general.chunk_id
    if general.document_id is not None and specific.document_id != general.document_id:
        return False
    return general.page_number is None or specific.page_number == general.page_number


def independent_source_count(sources: Sequence[ExpectedSource]) -> int:
    """Sources that need a chunk of their own: not implied by a different, more specific one."""
    count = 0
    for index, source in enumerate(sources):
        implied = any(
            _implies(other, source) and (not _implies(source, other) or other_index < index)
            for other_index, other in enumerate(sources)
            if other_index != index
        )
        count += 0 if implied else 1
    return count


def matched_sources(sources: Sequence[ExpectedSource], ref: RetrievedRef) -> set[int]:
    return {index for index, source in enumerate(sources) if source_matches(source, ref)}


def _dcg_gain(position: int) -> float:
    return 1.0 / math.log2(position + 1)


def retrieval_metrics(
    retrieved: Sequence[RetrievedRef], sources: Sequence[ExpectedSource], *, k: int
) -> RetrievalMetrics:
    if not sources:
        return RetrievalMetrics(None, None, None, None, None)
    top = list(retrieved[: max(1, k)])
    matches = [matched_sources(sources, ref) for ref in retrieved]
    first = next((rank for rank, found in enumerate(matches[: len(top)], start=1) if found), None)
    covered: set[int] = set()
    relevant_in_top = 0
    dcg = 0.0
    for position, found in enumerate(matches[: len(top)], start=1):
        if found:
            relevant_in_top += 1
        if found - covered:
            dcg += _dcg_gain(position)
        covered |= found
    gains = min(max(1, k), independent_source_count(sources))
    ideal = sum(_dcg_gain(position) for position in range(1, gains + 1))
    return RetrievalMetrics(
        hit_rate_at_k=1.0 if covered else 0.0,
        mrr=1.0 / first if first is not None else 0.0,
        recall_at_k=len(covered) / len(sources),
        precision_at_k=relevant_in_top / max(1, k),
        ndcg_at_k=dcg / ideal,
    )
