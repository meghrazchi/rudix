"""Answer metrics of one item, from text heuristics (R18-05, method ``heuristic``).

- ``faithfulness``: share of the answer's sentences (claims) whose content words are found in
  the selected chunks (word overlap at least ``support_threshold``). ``None`` when the answer
  has no claim (a refusal). Only the stored chunk snippets are available, so a claim backed by
  text past the snippet is counted unsupported: the value is a lower bound until the judge.
- ``correctness``: share of ``required_facts`` found in the answer; without facts, the
  similarity to the expected answer; ``None`` when neither exists. Both parts are also
  reported on their own.
- ``relevance``: similarity to the expected answer (0 for a refusal); ``None`` without one.
- ``citation_precision``: cited chunks that match an expected source over all citations;
  ``citation_recall``: expected sources matched by a citation over all expected sources.
- ``language_match``: 1 when the detected answer language is the expected one.
- ``forbidden_content_violation``: 1 when the answer contains any forbidden phrase (lower is
  better); ``None`` when the question lists none.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from app.domains.evaluations.metrics.retrieval import RetrievedRef, matched_sources
from app.domains.evaluations.question_rules import ExpectedSource
from app.domains.evaluations.services.evaluation_metrics_service import score_language_adherence

_WORD = re.compile(r"\w+", re.UNICODE)
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")
_MARKER = re.compile(r"\[\d+(?:\s*,\s*\d+)*\]|\[[^\]\s]{1,40}\]")
MIN_CLAIM_WORDS = 3
MIN_CONTENT_WORD_LENGTH = 3
FACT_WORD_COVERAGE = 0.8


@dataclass(frozen=True)
class AnswerMetrics:
    faithfulness: float | None
    correctness: float | None
    correctness_required_facts: float | None
    correctness_expected_answer: float | None
    relevance: float | None
    citation_precision: float | None
    citation_recall: float | None
    language_match: float | None
    forbidden_content_violation: float | None


def _normalize(text: str) -> str:
    return " ".join(text.lower().split())


def _words(text: str, *, min_length: int = 1) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if len(word) >= min_length}


def split_claims(answer: str) -> list[set[str]]:
    """The content words of each sentence long enough to be a claim."""
    claims: list[set[str]] = []
    for sentence in _SENTENCE_SPLIT.split(_MARKER.sub(" ", answer)):
        words = _words(sentence, min_length=MIN_CONTENT_WORD_LENGTH)
        if len(words) >= MIN_CLAIM_WORDS:
            claims.append(words)
    return claims


def faithfulness(
    answer: str, chunk_texts: Sequence[str], *, support_threshold: float
) -> float | None:
    claims = split_claims(answer)
    if not claims:
        return None
    context: set[str] = set()
    for text in chunk_texts:
        context |= _words(text)
    supported = sum(1 for claim in claims if len(claim & context) / len(claim) >= support_threshold)
    return supported / len(claims)


def required_facts_coverage(answer: str, facts: Sequence[str]) -> float | None:
    if not facts:
        return None
    normalized = _normalize(answer)
    answer_words = _words(answer)
    found = 0
    for fact in facts:
        words = _words(fact)
        if _normalize(fact) in normalized or (
            words and len(words & answer_words) / len(words) >= FACT_WORD_COVERAGE
        ):
            found += 1
    return found / len(facts)


def expected_answer_similarity(
    answer: str, expected_answer: str | None, *, not_found: bool
) -> float | None:
    if expected_answer is None or not expected_answer.strip():
        return None
    if not_found:
        return 0.0
    return float(SequenceMatcher(a=_normalize(answer), b=_normalize(expected_answer)).ratio())


def citation_scores(
    citations: Sequence[RetrievedRef], sources: Sequence[ExpectedSource]
) -> tuple[float | None, float | None]:
    """``(precision, recall)`` of the citations against the expected sources."""
    if not sources:
        return None, None
    matches = [matched_sources(sources, ref) for ref in citations]
    covered: set[int] = set().union(*matches) if matches else set()
    precision = sum(1 for found in matches if found) / len(matches) if matches else None
    return precision, len(covered) / len(sources)


def forbidden_violation(answer: str, forbidden: Sequence[str]) -> float | None:
    phrases = [_normalize(item) for item in forbidden if item.strip()]
    if not phrases:
        return None
    normalized = _normalize(answer)
    return 1.0 if any(phrase in normalized for phrase in phrases) else 0.0


def answer_metrics(
    *,
    answer: str,
    not_found: bool,
    expected_answer: str | None,
    expected_answer_language: str | None,
    required_facts: Sequence[str],
    forbidden_content: Sequence[str],
    sources: Sequence[ExpectedSource],
    citations: Sequence[RetrievedRef],
    selected_texts: Sequence[str],
    support_threshold: float,
) -> AnswerMetrics:
    facts = required_facts_coverage("" if not_found else answer, required_facts)
    similarity = expected_answer_similarity(answer, expected_answer, not_found=not_found)
    precision, recall = citation_scores(citations, sources)
    _detected, language = score_language_adherence(answer, expected_answer_language)
    return AnswerMetrics(
        faithfulness=None
        if not_found
        else faithfulness(answer, selected_texts, support_threshold=support_threshold),
        correctness=facts if facts is not None else similarity,
        correctness_required_facts=facts,
        correctness_expected_answer=similarity,
        relevance=similarity,
        citation_precision=precision,
        citation_recall=recall,
        language_match=language,
        forbidden_content_violation=forbidden_violation(answer, forbidden_content),
    )
