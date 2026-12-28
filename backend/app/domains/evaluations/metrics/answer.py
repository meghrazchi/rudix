"""Answer metrics of one item, from text heuristics (R18-05, method ``heuristic``).

- ``faithfulness``: share of the answer's sentences (claims) whose content words (stopwords of
  English, German, Spanish and French removed) are found in the selected chunks (word overlap
  at least ``support_threshold``). ``None`` with a note when the answer has no claim (a
  refusal) or is written without spaces between words (Chinese, Japanese, Korean). It reads
  the stored 400-character chunk snippets, so it is approximate until the judge.
- ``correctness``: share of ``required_facts`` found in the answer; without facts, the
  similarity to the expected answer; ``None`` when neither exists. Both parts are also
  reported on their own.
- ``citation_precision``: cited chunks that match an expected source over all citations;
  ``citation_recall``: expected sources matched by a citation over all expected sources.
- ``relevance``: not available from heuristics (it would repeat the expected answer
  similarity); always ``None`` until the judge (R18-06).
- ``language_match``: 1 when the detected answer language is the expected one (``None`` for a
  refusal).
- ``forbidden_content_violation``: 1 when the answer contains any forbidden phrase as whole
  words (case-insensitive; a phrase with CJK text matches as a substring); ``None`` when the
  question lists none. Lower is better.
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
_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uac00-\ud7af]")
CJK_SHARE = 0.3
STOPWORDS = frozenset(
    """
    the and for are but not you all any can had her was one our out has his how its may who did
    get let put say she too use that with have this will your from they been were what when
    which their there would about into than them these those then also each such only over
    der die das und ist nicht ein eine einen einem einer mit von zu den dem des auf für sie
    sich auch als wie bei aus nach wird sind war oder aber nur noch dass wir ihr
    los las del que por con para una uno unos unas como más pero sus les ese esa son fue ser
    est les des une dans pour pas qui sur par plus sont mais avec cette ses aux
    """.split()
)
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
    notes: dict[str, str]


def _normalize(text: str) -> str:
    return " ".join(text.casefold().split())


def _words(text: str, *, min_length: int = 1) -> set[str]:
    return {word for word in _WORD.findall(text.lower()) if len(word) >= min_length}


def is_unsegmented(text: str) -> bool:
    """Mostly Chinese, Japanese or Korean characters: no word boundaries to compare."""
    letters = [ch for ch in text if not ch.isspace()]
    return bool(letters) and len(_CJK.findall(text)) / len(letters) >= CJK_SHARE


def split_claims(answer: str) -> list[set[str]]:
    """The content words of each sentence long enough to be a claim."""
    claims: list[set[str]] = []
    for sentence in _SENTENCE_SPLIT.split(_MARKER.sub(" ", answer)):
        words = _words(sentence, min_length=MIN_CONTENT_WORD_LENGTH) - STOPWORDS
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


def _phrase_found(phrase: str, normalized_answer: str) -> bool:
    if _CJK.search(phrase):
        return phrase in normalized_answer
    pattern = r"\s+".join(re.escape(part) for part in phrase.split())
    return re.search(rf"(?<!\w){pattern}(?!\w)", normalized_answer) is not None


def forbidden_violation(answer: str, forbidden: Sequence[str]) -> float | None:
    phrases = [_normalize(item) for item in forbidden if item.strip()]
    if not phrases:
        return None
    normalized = _normalize(answer)
    return 1.0 if any(_phrase_found(phrase, normalized) for phrase in phrases) else 0.0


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
    notes: dict[str, str] = {"relevance": "unavailable_until_judge"}
    claim_score: float | None = None
    if not_found:
        notes["faithfulness"] = "refusal"
    elif is_unsegmented(answer):
        notes["faithfulness"] = "unsegmented_text"
    else:
        claim_score = faithfulness(answer, selected_texts, support_threshold=support_threshold)
        if claim_score is None:
            notes["faithfulness"] = "no_claims"
    language: float | None = None
    if not not_found:
        _detected, language = score_language_adherence(answer, expected_answer_language)
    return AnswerMetrics(
        faithfulness=claim_score,
        correctness=facts if facts is not None else similarity,
        correctness_required_facts=facts,
        correctness_expected_answer=similarity,
        relevance=None,
        citation_precision=precision,
        citation_recall=recall,
        language_match=language,
        forbidden_content_violation=forbidden_violation(answer, forbidden_content),
        notes=notes,
    )
