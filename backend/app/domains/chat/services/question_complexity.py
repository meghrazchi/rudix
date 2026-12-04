"""Deterministic question complexity classifier (1.2.0, R12-07).

Adaptive pipeline depth uses it to skip query rewriting and decomposition for simple
questions and to cap the number of sub-queries by complexity. It reads only the question
text, never makes a model call, and returns signal names and counts, never question text,
so the result can go into trust metadata and logs.

Signals (English, German, Spanish, French word lists, matched case-insensitively):

- ``long``: more words than the simple limit (``very_long`` above twice the limit).
- ``entities``: at least ``ENTITY_SIGNAL_MIN`` distinct entity-like tokens (capitalised
  words after the first token, quoted phrases, tokens with digits, acronyms).
- ``conjunction``: a coordinating conjunction joins two parts (``and``, ``or``, ``as well
  as``, ``und``, ``oder``, ``y``, ``o``, ``et``, ``ou``, ...), or a ``;`` separates them.
- ``comparison``: a comparison word (``compare``, ``versus``, ``difference``, ``than``, ...).
- ``multi_question``: more than one question mark.
- ``follow_up``: a follow-up marker (a leading pronoun such as ``it`` or ``that``, ``what
  about``, ``the same``, ``mentioned above``, ...). A follow-up is never simple, because
  rewriting is what turns it into a standalone query.

The level is ``simple`` without any signal, ``complex`` with a comparison, several
questions, a very long question, or three or more signals, and ``moderate`` otherwise.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

QuestionComplexity = Literal["simple", "moderate", "complex"]
ComplexitySignal = Literal[
    "long",
    "very_long",
    "entities",
    "conjunction",
    "comparison",
    "multi_question",
    "follow_up",
]

DEFAULT_SIMPLE_MAX_WORDS = 12
ENTITY_SIGNAL_MIN = 3

_WORD_RE = re.compile(r"[^\W_][\w'’.-]*", re.UNICODE)
_QUOTED_RE = re.compile(r"[\"“”«»]([^\"“”«»]{1,80})[\"“”«»]")
_ACRONYM_RE = re.compile(r"^[A-Z]{2,}[0-9]*$")

_CONJUNCTIONS: frozenset[str] = frozenset(
    {
        # English
        "and",
        "or",
        "also",
        "plus",
        # German
        "und",
        "oder",
        "sowie",
        # Spanish
        "y",
        "o",
        "e",
        "u",
        "además",
        # French
        "et",
        "ou",
        "ainsi",
    }
)
_CONJUNCTION_PHRASES: tuple[str, ...] = (
    "as well as",
    "in addition to",
    "along with",
    "sowie auch",
    "así como",
    "ainsi que",
)
_COMPARISON_WORDS: frozenset[str] = frozenset(
    {
        "compare",
        "compared",
        "comparing",
        "comparison",
        "versus",
        "vs",
        "vs.",
        "difference",
        "differences",
        "differ",
        "differs",
        "contrast",
        "than",
        "better",
        "worse",
        # German
        "vergleich",
        "vergleiche",
        "vergleichen",
        "unterschied",
        "unterschiede",
        "besser",
        "schlechter",
        # Spanish
        "comparar",
        "comparación",
        "diferencia",
        "diferencias",
        "mejor",
        "peor",
        # French
        "comparer",
        "comparaison",
        "différence",
        "différences",
        "meilleur",
        "pire",
    }
)
_FOLLOW_UP_LEADS: frozenset[str] = frozenset(
    {
        "it",
        "its",
        "that",
        "this",
        "these",
        "those",
        "they",
        "them",
        "he",
        "she",
        # German
        "dies",
        "diese",
        # Spanish
        "eso",
        "esto",
        "ese",
        "esa",
        "ellos",
        # French
        "cela",
        "ça",
        "ils",
        "elles",
    }
)
_FOLLOW_UP_PHRASES: tuple[str, ...] = (
    "what about",
    "how about",
    "and what",
    "the same",
    "mentioned above",
    "mentioned earlier",
    "you said",
    "previous answer",
    "the above",
    "was ist mit",
    "und was",
    "y qué",
    "qué pasa con",
    "et pour",
    "et qu'en est-il",
)

# R12-09: the follow-up detector of the condense step reuses these lists.
FOLLOW_UP_LEADS = _FOLLOW_UP_LEADS
FOLLOW_UP_PHRASES = _FOLLOW_UP_PHRASES


@dataclass(frozen=True)
class QuestionComplexityResult:
    """Classifier output: the level, the signals that fired, and counts only."""

    level: QuestionComplexity
    signals: tuple[ComplexitySignal, ...]
    word_count: int
    entity_count: int
    conjunction_count: int


def _sentence_start(question: str, start: int) -> bool:
    """True at the start of the question or after ``.``, ``?``, ``!`` (or ``¿``, ``¡``)."""
    before = question[:start].rstrip()
    return not before or before[-1] in ".?!¿¡"


def _entity_count(question: str) -> int:
    entities: set[str] = {match.strip().lower() for match in _QUOTED_RE.findall(question)}
    for match in _WORD_RE.finditer(question):
        token = match.group().strip(".'’-")
        if any(char.isdigit() for char in token) or _ACRONYM_RE.match(token):
            entities.add(token.lower())
        elif token[0].isupper() and not _sentence_start(question, match.start()):
            entities.add(token.lower())
    return len(entities)


def _phrase_count(text: str, phrases: tuple[str, ...]) -> int:
    return sum(len(re.findall(rf"(?<!\w){re.escape(phrase)}(?!\w)", text)) for phrase in phrases)


def classify_question(
    question: str, *, simple_max_words: int = DEFAULT_SIMPLE_MAX_WORDS
) -> QuestionComplexityResult:
    """Classify ``question``; an empty question is ``simple`` with no signals."""
    words = _WORD_RE.findall(question)
    lowered = [word.lower().rstrip(".") for word in words]
    text = " ".join(question.lower().split())
    signals: list[ComplexitySignal] = []

    word_count = len(words)
    if word_count > simple_max_words * 2:
        signals.append("very_long")
    elif word_count > simple_max_words:
        signals.append("long")

    entity_count = _entity_count(question)
    if entity_count >= ENTITY_SIGNAL_MIN:
        signals.append("entities")

    # A conjunction joins two parts only between words, never as the first word.
    conjunction_count = sum(1 for word in lowered[1:] if word in _CONJUNCTIONS)
    conjunction_count += _phrase_count(text, _CONJUNCTION_PHRASES) + question.count(";")
    if conjunction_count:
        signals.append("conjunction")

    if any(word in _COMPARISON_WORDS for word in lowered):
        signals.append("comparison")
    if question.count("?") > 1:
        signals.append("multi_question")
    if (lowered and lowered[0] in _FOLLOW_UP_LEADS) or _phrase_count(text, _FOLLOW_UP_PHRASES):
        signals.append("follow_up")

    return QuestionComplexityResult(
        level=_level(signals),
        signals=tuple(signals),
        word_count=word_count,
        entity_count=entity_count,
        conjunction_count=conjunction_count,
    )


def _level(signals: list[ComplexitySignal]) -> QuestionComplexity:
    if not signals:
        return "simple"
    decisive = {"comparison", "multi_question", "very_long"}
    if decisive.intersection(signals) or len(signals) >= 3:
        return "complex"
    return "moderate"


def max_sub_queries_for(
    result: QuestionComplexityResult, *, configured_max: int, moderate_max: int
) -> int:
    """Sub-query cap by complexity: none for simple questions, ``moderate_max`` for moderate
    ones, the configured maximum for complex ones (never above the configured maximum)."""
    if result.level == "simple":
        return 0
    if result.level == "moderate":
        return min(moderate_max, configured_max)
    return configured_max
