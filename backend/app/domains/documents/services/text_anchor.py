"""Find a quoted passage again in another rendering of the same text.

A citation's quote comes from a chunk, while the page it must be marked on is a PDF text
layer, OCR words, or the cleaned page text. Those differ in line breaks, hyphenation,
ligatures, Unicode forms, bidi marks, and table pipes. ``fold`` reduces a text to the
characters that survive all of that and remembers where each one came from, so a match is an
exact match of the content and its position in the original text is known.

A passage that occurs several times is told apart by the text around it. When that does not
settle it, nothing is returned: no mark is better than a mark on the wrong passage.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

# Characters of context compared on each side of a passage that occurs more than once.
CONTEXT_CHARS = 240
_LAYOUT_CHARS = frozenset("|*#_`\u0640")  # table and heading markup, Arabic tatweel
_DROPPED_CATEGORIES = frozenset({"Cc", "Cf", "Mn", "Pd", "Zl", "Zp", "Zs"})
# Persian and Arabic letters that fonts and OCR use for one another.
_SAME_LETTER = {"\u06cc": "\u064a", "\u0649": "\u064a", "\u06a9": "\u0643"}


@lru_cache(maxsize=8192)
def fold_char(char: str) -> str:
    """``char`` without case, accents, ligatures, and layout; empty when it carries no text."""
    folded = []
    for part in unicodedata.normalize("NFKD", char):
        if part in _LAYOUT_CHARS or unicodedata.category(part) in _DROPPED_CATEGORIES:
            continue
        folded.append(_SAME_LETTER.get(part, part))
    return "".join(folded).casefold()


@dataclass(frozen=True)
class FoldedText:
    text: str
    # Position in the source text of each character of ``text``.
    positions: tuple[int, ...]

    def source_span(self, start: int, end: int) -> tuple[int, int]:
        """Source offsets (end exclusive) of ``text[start:end]``, which is not empty."""
        return self.positions[start], self.positions[end - 1] + 1


def fold(text: str) -> FoldedText:
    parts: list[str] = []
    positions: list[int] = []
    for offset, char in enumerate(text):
        folded = fold_char(char)
        if folded:
            parts.append(folded)
            positions.extend([offset] * len(folded))
    return FoldedText("".join(parts), tuple(positions))


def _occurrences(haystack: str, needle: str) -> list[int]:
    found: list[int] = []
    start = haystack.find(needle)
    while start != -1:
        found.append(start)
        start = haystack.find(needle, start + 1)
    return found


def _common_prefix(left: str, right: str) -> int:
    length = 0
    for a, b in zip(left, right, strict=False):
        if a != b:
            break
        length += 1
    return length


def find_folded(
    haystack: str, needle: str, *, before: str = "", after: str = ""
) -> tuple[int, int] | None:
    """The one place of ``needle`` in ``haystack`` (all folded), or None.

    ``before`` and ``after`` are the texts around the needle where it was quoted. They choose
    between several places; a tie is no result.
    """
    if not needle:
        return None
    places = _occurrences(haystack, needle)
    if not places:
        return None
    if len(places) > 1:
        before, after = before[-CONTEXT_CHARS:][::-1], after[:CONTEXT_CHARS]
        scored = []
        for place in places:
            end = place + len(needle)
            left = haystack[max(0, place - CONTEXT_CHARS) : place][::-1]
            right = haystack[end : end + CONTEXT_CHARS]
            scored.append((_common_prefix(left, before) + _common_prefix(right, after), place))
        scored.sort(reverse=True)
        if scored[0][0] == scored[1][0]:
            return None
        places = [scored[0][1]]
    return places[0], places[0] + len(needle)


def find_passage(source: str, quote: str) -> tuple[int, int] | None:
    """Offsets in ``source`` of ``quote`` when it occurs there; the first of several places."""
    folded, needle = fold(source), fold(quote).text
    start = folded.text.find(needle) if needle else -1
    return None if start == -1 else folded.source_span(start, start + len(needle))


@dataclass(frozen=True)
class PageSpan:
    page_number: int
    start: int
    end: int


def locate_on_pages(
    pages: Sequence[tuple[int, str]],
    *,
    chunk_text: str,
    start: int,
    end: int,
    page_hint: int | None = None,
) -> list[PageSpan]:
    """Where ``chunk_text[start:end]`` stands on ``pages`` (number, text), in page order.

    One span per page the passage touches; empty when its place is not certain. ``page_hint``
    (the chunk's page) decides only when the surrounding text could not.
    """
    folded = [(number, fold(text)) for number, text in pages]
    whole = "".join(page.text for _, page in folded)
    needle = fold(chunk_text[start:end]).text
    match = find_folded(
        whole,
        needle,
        before=fold(chunk_text[:start]).text,
        after=fold(chunk_text[end:]).text,
    )
    if match is None:
        # (offset of the page in ``whole``, its text) of the hinted page, when it is known.
        hinted, passed = None, 0
        for number, page in folded:
            if number == page_hint:
                hinted = passed, page.text
            passed += len(page.text)
        if not needle or hinted is None or hinted[1].count(needle) != 1:
            return []
        begin = hinted[0] + hinted[1].index(needle)
        match = begin, begin + len(needle)
    spans: list[PageSpan] = []
    offset = 0
    for number, page in folded:
        begin = max(match[0] - offset, 0)
        finish = min(match[1] - offset, len(page.text))
        if begin < finish:
            spans.append(PageSpan(number, *page.source_span(begin, finish)))
        offset += len(page.text)
    return spans
