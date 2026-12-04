"""Deterministic follow-up detection for the condense step (1.2.0, R12-09).

A question asked in a session with earlier turns needs the model only when it may lean on
them. The check reads the question alone, makes no model call, and returns a reason code,
never question text:

- ``reference``: a pronoun or demonstrative that may point at an earlier turn (``it``,
  ``they``, ``that``, ``there``, ``the former``; German, Spanish, French equivalents),
  anywhere in the question;
- ``phrase``: a follow-up phrase (``what about``, ``the same``, ``you said``, ...);
- ``ellipsis``: a fragment of at most ``ELLIPSIS_MAX_WORDS`` words (``Why?``, ``And in
  2023?``) or a question that opens with a conjunction (``and``, ``but``, ``also``, ...).

Without any of these the question is treated as standalone and kept unchanged. A false
positive only costs one helper-model call, which then returns the question as it is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from app.domains.chat.services.question_complexity import (
    FOLLOW_UP_LEADS,
    FOLLOW_UP_PHRASES,
)

FollowUpReason = Literal["reference", "phrase", "ellipsis"]

ELLIPSIS_MAX_WORDS = 3

_WORD_RE = re.compile(r"[^\W\d_][\w'’]*", re.UNICODE)

# Pronouns and demonstratives that usually refer back. Very common articles that double as
# pronouns (German "das", "die", "es", "sie") are left out: they would flag most questions.
_REFERENCE_WORDS: frozenset[str] = frozenset(
    {
        # English
        "it",
        "its",
        "itself",
        "they",
        "them",
        "their",
        "theirs",
        "this",
        "that",
        "these",
        "those",
        "he",
        "him",
        "his",
        "she",
        "her",
        "there",
        "former",
        "latter",
        # German
        "dies",
        "diese",
        "dieser",
        "dieses",
        "ihm",
        "ihn",
        "dort",
        "davon",
        "darüber",
        # Spanish
        "eso",
        "esto",
        "ese",
        "esa",
        "esos",
        "esas",
        "él",
        "ella",
        "ellos",
        "ellas",
        "allí",
        # French
        "cela",
        "ça",
        "ceci",
        "celui",
        "celle",
        "ceux",
        "il",
        "elle",
        "ils",
        "elles",
        "là",
    }
)
_LEADING_CONJUNCTIONS: frozenset[str] = frozenset(
    {"and", "but", "or", "also", "und", "aber", "auch", "y", "pero", "también", "et", "mais"}
)


@dataclass(frozen=True)
class FollowUpCheck:
    """Whether the question may depend on earlier turns, and why (no text)."""

    needs_model: bool
    reason: FollowUpReason | None = None


def check_follow_up(question: str) -> FollowUpCheck:
    """Classify ``question``; an empty question never needs the model."""
    words = [word.lower() for word in _WORD_RE.findall(question)]
    if not words:
        return FollowUpCheck(needs_model=False)
    if any(word in _REFERENCE_WORDS or word in FOLLOW_UP_LEADS for word in words):
        return FollowUpCheck(needs_model=True, reason="reference")
    text = " ".join(question.lower().split())
    if any(re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", text) for phrase in FOLLOW_UP_PHRASES):
        return FollowUpCheck(needs_model=True, reason="phrase")
    if len(words) <= ELLIPSIS_MAX_WORDS or words[0] in _LEADING_CONJUNCTIONS:
        return FollowUpCheck(needs_model=True, reason="ellipsis")
    return FollowUpCheck(needs_model=False)
