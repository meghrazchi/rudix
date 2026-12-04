"""Cheap source-disagreement signal for adaptive conflict detection (1.2.0, R12-07).

The model-based conflict detector (F301) runs only when this deterministic pre-check finds
that two retrieved documents may disagree. It looks for three kinds of signal:

- ``numbers``: the same term is followed by different numbers in two documents (for example
  "fee 30" and "fee 45").
- ``dates``: the same as ``numbers`` for dates (ISO dates and four-digit years).
- ``negation``: a term from the question is negated in one document ("not", "never",
  "nicht", "jamais", ...) and stated without a negation in another.

It returns signal kinds and a document count only; no source text leaves this module.
Every chunk it sees was already retrieved within the organisation and the user's scope.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

DisagreementKind = Literal["numbers", "dates", "negation"]

# A number is keyed by the nearest content word within this many tokens before it.
_KEY_WINDOW = 3
# A term is negated when it follows a negation word within this many tokens.
_NEGATION_WINDOW = 3
_MIN_TERM_CHARS = 3

_TOKEN_RE = re.compile(
    r"\d{4}-\d{2}-\d{2}|\d+(?:[.,]\d+)*%?|[^\W\d_]+(?:['’][^\W\d_]+)?",
    re.UNICODE,
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_YEAR_RE = re.compile(r"^(?:19|20)\d{2}$")

_NEGATIONS: frozenset[str] = frozenset(
    {
        "not",
        "no",
        "never",
        "none",
        "cannot",
        "without",
        "neither",
        "nor",
        "isn't",
        "aren't",
        "doesn't",
        "don't",
        "won't",
        "can't",
        "nicht",
        "kein",
        "keine",
        "keinen",
        "nie",
        "niemals",
        "ohne",
        "nunca",
        "ningún",
        "ninguna",
        "sin",
        "ne",
        "pas",
        "jamais",
        "aucun",
        "aucune",
        "sans",
    }
)
_STOPWORDS: frozenset[str] = frozenset(
    {
        "the",
        "and",
        "for",
        "are",
        "was",
        "were",
        "with",
        "from",
        "this",
        "that",
        "have",
        "has",
        "had",
        "will",
        "shall",
        "must",
        "may",
        "can",
        "per",
        "of",
        "to",
        "in",
        "on",
        "at",
        "by",
        "is",
        "be",
        "der",
        "die",
        "das",
        "und",
        "ist",
        "sind",
        "mit",
        "von",
        "für",
        "los",
        "las",
        "del",
        "con",
        "por",
        "para",
        "les",
        "des",
        "une",
        "est",
        "sont",
        "avec",
        "pour",
        "what",
        "when",
        "how",
        "who",
        "which",
        "does",
        "did",
    }
)


@dataclass(frozen=True)
class DisagreementSignal:
    detected: bool
    kinds: tuple[DisagreementKind, ...]
    document_count: int


@dataclass
class _DocumentFacts:
    numbers: dict[str, set[str]]
    dates: dict[str, set[str]]
    negated: set[str]
    affirmed: set[str]


def _tokens(text: str) -> list[str]:
    return [token.lower() for token in _TOKEN_RE.findall(text)]


def _is_content(token: str) -> bool:
    return (
        len(token) >= _MIN_TERM_CHARS
        and not token[0].isdigit()
        and token not in _STOPWORDS
        and token not in _NEGATIONS
    )


def _key_before(tokens: list[str], index: int) -> str | None:
    for back in range(index - 1, max(index - 1 - _KEY_WINDOW, -1), -1):
        if _is_content(tokens[back]):
            return tokens[back]
    return None


def _facts(texts: Iterable[str]) -> _DocumentFacts:
    facts = _DocumentFacts(
        numbers=defaultdict(set), dates=defaultdict(set), negated=set(), affirmed=set()
    )
    for text in texts:
        tokens = _tokens(text)
        last_negation = -_NEGATION_WINDOW - 1
        for index, token in enumerate(tokens):
            if token in _NEGATIONS:
                last_negation = index
                continue
            if token[0].isdigit():
                key = _key_before(tokens, index)
                if key is None:
                    continue
                is_date = bool(_ISO_DATE_RE.match(token) or _YEAR_RE.match(token))
                target = facts.dates if is_date else facts.numbers
                target[key].add(token.rstrip("%").replace(",", "."))
                continue
            if not _is_content(token):
                continue
            if index - last_negation <= _NEGATION_WINDOW:
                facts.negated.add(token)
            else:
                facts.affirmed.add(token)
    return facts


def _keyed_values_differ(left: dict[str, set[str]], right: dict[str, set[str]]) -> bool:
    return any(key in right and not (values & right[key]) for key, values in left.items())


def detect_source_disagreement(
    question: str, chunks: Sequence[tuple[str, str]]
) -> DisagreementSignal:
    """``chunks`` are ``(document_id, text)`` pairs; disagreement needs two documents."""
    by_document: dict[str, list[str]] = defaultdict(list)
    for document_id, text in chunks:
        by_document[document_id].append(text)
    document_count = len(by_document)
    if document_count < 2:
        return DisagreementSignal(detected=False, kinds=(), document_count=document_count)

    question_terms = {token for token in _tokens(question) if _is_content(token)}
    facts = [_facts(texts) for texts in by_document.values()]
    kinds: list[DisagreementKind] = []
    pairs = [(a, b) for i, a in enumerate(facts) for b in facts[i + 1 :]]
    if any(_keyed_values_differ(a.numbers, b.numbers) for a, b in pairs):
        kinds.append("numbers")
    if any(_keyed_values_differ(a.dates, b.dates) for a, b in pairs):
        kinds.append("dates")
    if any(
        question_terms & ((a.negated & b.affirmed) | (b.negated & a.affirmed)) for a, b in pairs
    ):
        kinds.append("negation")
    return DisagreementSignal(
        detected=bool(kinds), kinds=tuple(kinds), document_count=document_count
    )
