"""Related document recall for multi-document evaluation questions (R14-10).

A multi-document question names every document its answer needs. Related document
recall is the share of those documents that reached the answer context. The metric is
computed over the questions that name two or more documents; with none it is ``None``
(not a perfect score). The 1.4.0 related-document expansion (``graph_document_expansion``)
is judged by how much it raises this value without lowering the other accuracy metrics
(docs/12_EVALUATION_AND_MONITORING.md). Inputs are document identifiers; nothing here
reads or returns document text.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

MIN_EXPECTED_DOCUMENTS = 2


def question_recall(expected: Sequence[str], retrieved: Iterable[str]) -> float | None:
    """Share of the expected documents found among the retrieved ones.

    ``None`` when fewer than two distinct documents are expected (not a multi-document
    question).
    """
    wanted = set(expected)
    if len(wanted) < MIN_EXPECTED_DOCUMENTS:
        return None
    return len(wanted & set(retrieved)) / len(wanted)


def related_document_recall(
    cases: Iterable[tuple[Sequence[str], Iterable[str]]],
) -> float | None:
    """Mean recall over the multi-document cases ``(expected, retrieved)``; ``None`` if none."""
    scores = [
        score
        for expected, retrieved in cases
        if (score := question_recall(expected, retrieved)) is not None
    ]
    if not scores:
        return None
    return round(sum(scores) / len(scores), 4)
