"""Repairs of extracted text before chunking: wrapped lines, hyphenation, odd characters.

PDF and OCR text ends a line where the page ended it, splits words at the line end and uses
ligatures or Arabic presentation forms. Search and embeddings then see broken words. The
repairs work on one block of lines; the stored page text is never changed. The zero-width
non-joiner stays: Persian words need it.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Sequence

_DROPPED = dict.fromkeys(
    map(ord, "\u00ad\u200b\u2060\ufeff\u200e\u200f\u202a\u202b\u202c\u202d\u202e")
)
# Latin ligatures and Arabic presentation forms (a PDF font artefact, not another letter).
_COMPATIBILITY = re.compile("[\ufb00-\ufb06\ufb50-\ufdff\ufe70-\ufefc]")
_HYPHEN_END = re.compile(r"([^\W\d_]{2,})[-\u2010]$")
_WORD_START = re.compile(r"[^\W\d_]+")
_WORDS = re.compile(r"[^\W\d_]+(?:[-\u2010][^\W\d_]+)*")
# "Ein- und Ausgang", "pre- and post-war": the hyphen belongs to the word.
_SUSPENDED = frozenset({"und", "oder", "bzw", "and", "or", "to", "et", "ou", "y", "o", "u"})
_FULL_LINE_SHARE = 0.6
_MIN_FULL_LINE = 24


def repair_characters(text: str) -> str:
    cleaned = text.translate(_DROPPED)
    return _COMPATIBILITY.sub(lambda m: unicodedata.normalize("NFKC", m.group()), cleaned)


def hyphen_vocabulary(texts: Iterable[str]) -> frozenset[str]:
    """The hyphenated words written inside lines; empty when no line ends in a hyphen."""
    texts = list(texts)
    if not any(_HYPHEN_END.search(line) for text in texts for line in text.split("\n")):
        return frozenset()
    return frozenset(
        word.casefold().replace("\u2010", "-")
        for text in texts
        for word in _WORDS.findall(text)
        if "-" in word or "\u2010" in word
    )


def line_width(text: str) -> int:
    """The longest line of a page: the measure for a line that was wrapped."""
    return max((len(line) for line in text.split("\n")), default=0)


def join_lines(lines: Sequence[str], *, width: int, hyphenated: frozenset[str]) -> str:
    """One paragraph from its lines. A line that did not fill the page width ended on purpose
    (an address, a form field) and keeps its line break."""
    joined = ""
    previous = ""
    for raw in lines:
        line = repair_characters(raw).strip()
        if not line:
            continue
        joined = _append(joined, line, len(previous), width, hyphenated) if joined else line
        previous = line
    return joined


def continue_text(before: str, after: str) -> str:
    """One sentence that goes on after a page break."""
    return _append(before, after, _MIN_FULL_LINE, 0, frozenset())


def _append(joined: str, line: str, previous: int, width: int, hyphenated: frozenset[str]) -> str:
    broken = _HYPHEN_END.search(joined)
    start = _WORD_START.match(line)
    if broken and start and line[0].islower():
        if start.group().casefold() in _SUSPENDED:
            return f"{joined} {line}"
        compound = f"{broken.group(1)}-{start.group()}".casefold()
        return joined + line if compound in hyphenated else joined[:-1] + line
    wrapped = previous >= max(_MIN_FULL_LINE, _FULL_LINE_SHARE * width) or line[0].islower()
    return f"{joined} {line}" if wrapped else f"{joined}\n{line}"
