"""The sentences of an answer, as a reader sees them: Markdown lines, list items, table rows.

``quote_finder.sentences`` splits document text. An answer needs more care, because a number
is shown at the end of every range: code blocks stay whole, a decoration such as ``**`` stays
outside, table rows end before their last bar, and headings carry no source.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from app.domains.chat.services.quote_finder import sentences

SegmentKind = Literal["text", "code", "row", "heading"]

_FENCE_RE = re.compile(r"[ \t]*(```+|~~~+)")
_HEADING_RE = re.compile(r"[ \t]*#{1,6}[ \t]+")
_PREFIX_RE = re.compile(
    r"[ \t]*(?:>[ \t]*)*(?:(?:[-*+\u2022\u25cf\u25aa]|\d{1,3}[.)])[ \t]+)?(?:\[[ xX]\][ \t]+)?"
)
_RULER_RE = re.compile(r"[ \t]*\|?[ \t]*:?-{2,}[-:| \t]*$")
_INLINE_CODE_RE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)")
_DECORATION_AFTER_STOP_RE = re.compile(r"(?<=[.!?\u061f\u06d4])[*_~]+")
_TRAILING_DECORATION_RE = re.compile(r"[*_~]+$")
_CLOSERS = "\"'\u201d\u2019\u00bb)]"
_STOPS = ".!?\u061f\u06d4\u3002\uff01\uff1f"
# "in the U.S. market", "z. B. am 1. Januar": the text goes on after the full stop.
_DOTTED_RE = re.compile(r"(?:^|[\s(])(?:[^\W\d_]\.){2,}$")
_NEVER_LAST_RE = re.compile(
    r"(?:^|[\s(])(?:nos?|nr|dr|mr|mrs|ms|prof|art|abs|sec|fig|vs|ca|approx|bzw|ggf|inkl|zzgl|max"
    r"|min|tel|str|p\.ej|n\u00fam|p\u00e1g|p|pp|s|vgl|env|ch|al)\.$",
    re.IGNORECASE,
)
_ORDINAL_RE = re.compile(r"(?:^|\s)\d{1,2}\.$")
# "in der 2. Klasse": after an article or a preposition the number is an ordinal.
_ORDINAL_PHRASE_RE = re.compile(
    r"(?:^|\s)(?:de[rmns]|die|das|im|am|vom|zu[mr]|ab|bis|seit|jede[rmns]?)\s+\d{1,2}\.$",
    re.IGNORECASE,
)
_MONTH_RE = re.compile(
    r"(?:jan|feb|m\u00e4r|mar|apr|ma[iy]|jun|jul|aug|sep|o[kc]t|nov|de[zc]|quartal|tag|woche"
    r"|monat|jahr|etage|absatz|kapitel)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Segment:
    """``text[start:end]`` is one sentence, list item, table row, or code block."""

    start: int
    end: int
    kind: SegmentKind = "text"


def _goes_on(before: str, after: str) -> bool:
    """Whether the full stop between two pieces belongs to an abbreviation or an ordinal."""
    if _NEVER_LAST_RE.search(before):
        return True
    begins_small = after[:1].islower() or after[:1].isdigit()
    if _DOTTED_RE.search(before):
        return begins_small
    if _ORDINAL_PHRASE_RE.search(before):
        return True
    if _ORDINAL_RE.search(before):
        return after[:1].islower() or _MONTH_RE.match(after) is not None
    return False


def _masked(line: str) -> str:
    """``line`` with the same length, without full stops that end no sentence."""
    line = _INLINE_CODE_RE.sub(lambda found: "x" * len(found.group()), line)
    return _DECORATION_AFTER_STOP_RE.sub(lambda found: '"' * len(found.group()), line)


def _line_sentences(line: str) -> Iterator[tuple[int, int]]:
    masked = _masked(line)
    current: tuple[int, int] | None = None
    for start, end in sentences(masked):
        if current is not None and _goes_on(
            masked[current[0] : current[1]], masked[start:end].lstrip(_CLOSERS + "*_(")
        ):
            current = current[0], end
            continue
        if current is not None:
            yield current
        current = start, end
    if current is not None:
        yield current


def _visible_end(line: str, start: int, end: int, limit: int) -> int:
    """The end with closing quotes, but in front of closing decoration after a full stop, so
    that something put there stays inside the bold text it belongs to."""
    while end < limit and line[end] in _CLOSERS:
        end += 1
    decoration = _TRAILING_DECORATION_RE.search(line, start, end)
    if decoration is not None and decoration.start() > start:
        if not line[decoration.start() - 1].isalnum():
            return decoration.start()
    return end


def _row(line: str) -> tuple[int, int] | None:
    """The cells of a table row, without the outer bars."""
    start = len(line) - len(line.lstrip(" \t|"))
    end = len(line.rstrip().removesuffix("|").rstrip())
    return (start, end) if start < end else None


def segments(text: str) -> list[Segment]:
    found: list[Segment] = []
    offset = 0
    # Start of the open code block and its fence.
    code: tuple[int, str] | None = None
    header_row = False
    for raw in text.splitlines(keepends=True):
        line = raw.rstrip()
        begin, offset = offset, offset + len(raw)
        fence = _FENCE_RE.match(line)
        if code is not None:
            closes = fence is not None and fence.group(1).startswith(code[1])
            if closes and line.strip() == fence.group(1):  # type: ignore[union-attr]
                found.append(Segment(code[0], begin + len(line), "code"))
                code = None
            continue
        if fence is not None:
            code = begin + fence.start(1), fence.group(1)
            continue
        if line.lstrip().startswith("|"):
            if _RULER_RE.match(line):
                if header_row and found:
                    # The row above names the columns.
                    found[-1] = Segment(found[-1].start, found[-1].end, "heading")
                header_row = False
                continue
            row = _row(line)
            header_row = row is not None
            if row is not None:
                found.append(Segment(begin + row[0], begin + row[1], "row"))
            continue
        header_row = False
        heading = _HEADING_RE.match(line)
        if heading is not None:
            found.append(Segment(begin + heading.end(), begin + len(line), "heading"))
            continue
        prefix = _PREFIX_RE.match(line)
        skipped = prefix.end() if prefix is not None else 0
        body = line[skipped:]
        spans = list(_line_sentences(body))
        for index, (start, end) in enumerate(spans):
            limit = spans[index + 1][0] if index + 1 < len(spans) else len(body)
            end = _visible_end(body, start, end, limit)
            found.append(Segment(begin + skipped + start, begin + skipped + end))
    return [
        segment
        for segment in found
        if any(char.isalnum() for char in text[segment.start : segment.end])
    ]


def segment_at(found: list[Segment], position: int) -> int | None:
    """The segment that the character in front of ``position`` belongs to, closing quotes,
    decoration, and bars behind a segment included."""
    index = None
    for number, segment in enumerate(found):
        if segment.start >= position:
            break
        index = number
    return index


def sentence_key(text: str) -> str:
    """The sentence for comparing two versions of an answer: white space, decoration, and
    closing punctuation do not matter."""
    plain = " ".join(re.sub(r"[*_`~#>|]+", " ", text).split())
    return plain.strip(_STOPS + _CLOSERS + " :;,\u060c\u061b")


def utf16_length(text: str) -> int:
    """Length as JavaScript counts it."""
    return len(text) + sum(1 for char in text if ord(char) > 0xFFFF)
