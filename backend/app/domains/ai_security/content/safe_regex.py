"""Organization-supplied patterns with a real time budget (R19-05).

``re`` cannot be interrupted, so a catastrophic pattern would hold a thread and the GIL for
minutes. The ``regex`` package takes a ``timeout`` that its matching loop checks, and releases
the GIL while it matches (``concurrent=True``). It is already part of every installation:
``tiktoken`` (a direct dependency) requires it, so no dependency is added.

Compilation has no timeout, so the pattern length and the product of its repeat bounds are
capped. Constructs whose cost cannot be estimated (recursion, fuzzy matching) are refused.
"""

from __future__ import annotations

import re
from functools import lru_cache
from time import monotonic
from typing import Any

import regex  # type: ignore[import-untyped]

from app.core.config import settings

_BOUNDS = re.compile(r"\{(\d*)(?:,(\d*))?\}")
_FUZZY = re.compile(r"\{[^{}]*[eids][^{}]*(?:<|\})", re.ASCII)
_PROPERTY = re.compile(r"\\[pPNxgu]\{[^{}]*\}")
_RECURSION = re.compile(r"\(\?(?:R|[+-]?\d|&|P>)")
_NAMED_LIST = re.compile(r"\\L<")
_MAX_REPEAT_PRODUCT = 10_000


class PatternError(ValueError):
    """The pattern is refused; the message never contains it."""


class PatternTimeoutError(Exception):
    """The pattern did not finish within its budget."""


def _repeat_product(pattern: str) -> int:
    product = 1
    for low, high in _BOUNDS.findall(pattern):
        product *= max(1, int(low or 0), int(high or 0))
        if product > _MAX_REPEAT_PRODUCT:
            break
    return product


@lru_cache(maxsize=512)
def _compiled(pattern: str, ignore_case: bool) -> Any:
    flags = regex.VERSION0 | (regex.IGNORECASE if ignore_case else 0)
    return regex.compile(pattern, flags)


def check_pattern(pattern: str) -> None:
    """Raise ``PatternError`` unless the pattern compiles and is bounded."""
    if len(pattern) > settings.ai_security_regex_max_length:
        raise PatternError(
            f"The pattern is longer than {settings.ai_security_regex_max_length} characters"
        )
    bare = _PROPERTY.sub("", pattern)
    if _RECURSION.search(bare) or _FUZZY.search(bare) or _NAMED_LIST.search(bare):
        raise PatternError("Recursion, fuzzy matching, and named lists are not supported")
    if _repeat_product(bare) > _MAX_REPEAT_PRODUCT:
        raise PatternError("The repeat counts of the pattern are too large")
    try:
        compiled = _compiled(pattern, False)
    except (regex.error, OverflowError, RecursionError, ValueError):
        raise PatternError("The pattern is not a valid regular expression") from None
    try:
        empty = compiled.search("", timeout=0.1, concurrent=True)
    except TimeoutError:  # pragma: no cover - nothing to backtrack over in an empty text
        empty = None
    if empty is not None:
        raise PatternError("The pattern matches an empty text")


def budget_for(text: str) -> int:
    """Milliseconds one pattern may spend on ``text``: the base budget per 100,000
    characters, capped, so a long document is not cut off by its length alone."""
    base = settings.ai_security_regex_timeout_ms
    return min(base * (1 + len(text) // 100_000), base * 20)


def find_matches(
    pattern: str, text: str, *, ignore_case: bool, budget_ms: int, max_matches: int
) -> list[tuple[int, int]]:
    """Spans of up to ``max_matches`` matches; raises ``PatternTimeoutError``."""
    compiled = _compiled(pattern, ignore_case)
    deadline = monotonic() + budget_ms / 1000
    spans: list[tuple[int, int]] = []
    position = 0
    while len(spans) < max_matches and position <= len(text):
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise PatternTimeoutError
        try:
            match = compiled.search(text, position, timeout=remaining, concurrent=True)
        except TimeoutError:
            raise PatternTimeoutError from None
        if match is None:
            break
        start, end = match.span()
        if end > start:
            spans.append((start, end))
        position = max(end, start + 1)
    return spans
