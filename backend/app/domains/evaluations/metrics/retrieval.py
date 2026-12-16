"""Retrieval metrics against all expected sources of a question (R18-05).

A retrieved chunk matches an expected source when the source names a chunk and the chunk id is
equal, or else when the document (if the source names one) and the page (if it names one) are
equal. A question without expected sources has no retrieval metrics (``None``, never zero).

- ``hit_rate_at_k``: 1 when any of the first k chunks matches a source.
- ``mrr``: reciprocal rank of the first matching chunk over the whole retrieved list.
- ``recall_at_k``: share of expected sources matched by the first k chunks.
- ``precision_at_k``: matching chunks among the first k, divided by the number of chunks in
  those k (fewer than k when fewer were retrieved); 0 for an empty retrieval.
- ``ndcg_at_k``: binary gain, a chunk gains 1 only when it matches a source no earlier chunk
  matched (so repeats of one source add nothing); the ideal list has min(k, sources) gains.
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
    first = next((rank for rank, found in enumerate(matches, start=1) if found), None)
    covered: set[int] = set()
    relevant_in_top = 0
    dcg = 0.0
    for position, found in enumerate(matches[: len(top)], start=1):
        if found:
            relevant_in_top += 1
        if found - covered:
            dcg += _dcg_gain(position)
        covered |= found
    ideal = sum(_dcg_gain(position) for position in range(1, min(max(1, k), len(sources)) + 1))
    return RetrievalMetrics(
        hit_rate_at_k=1.0 if covered else 0.0,
        mrr=1.0 / first if first is not None else 0.0,
        recall_at_k=len(covered) / len(sources),
        precision_at_k=relevant_in_top / len(top) if top else 0.0,
        ndcg_at_k=dcg / ideal,
    )
