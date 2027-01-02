"""Takes statements without a source out of a report section.

A chat answer shows such a sentence without a number. A report is passed on and read later, so
it holds only what a document supports. The rule works on lines, because the report is written
as short list items with one statement each, and it calls no model:

- a line stays when a source backs at least one of its sentences;
- a question, a label ("Deadlines:"), or the parent of a nested list stays only when a line
  with a source belongs to it;
- a table stays whole when one of its rows has a source: its header never has one.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from app.domains.chat.services.answer_sentences import utf16_length

_BULLET_RE = re.compile(r"(?:[-*+]|\d+[.)])\s")
_LABEL_ENDS = (":", "?", "\uff1a", "\u061f")


@dataclass(frozen=True)
class _Line:
    text: str
    start: int
    end: int
    sourced: bool

    @property
    def content(self) -> str:
        return self.text.strip()

    @property
    def level(self) -> int:
        """Depth: a list item is deeper than the plain line above it."""
        indent = len(self.text) - len(self.text.lstrip())
        return indent * 2 + (1 if _BULLET_RE.match(self.text.lstrip()) else 0)

    @property
    def is_label(self) -> bool:
        return self.content.startswith("#") or self.content.rstrip("*_ ").endswith(_LABEL_ENDS)

    @property
    def is_table(self) -> bool:
        return self.content.startswith("|")


def _lines(body: str, sources: list[dict[str, Any]]) -> list[_Line]:
    lines: list[_Line] = []
    start = 0
    for text in body.splitlines(keepends=True):
        end = start + utf16_length(text)
        sourced = any(item["start"] < end and item["end"] > start for item in sources)
        lines.append(_Line(text, start, end, sourced))
        start = end
    return lines


def _leads_to_source(lines: list[_Line], number: int) -> bool:
    line = lines[number]
    for following in lines[number + 1 :]:
        if not following.content:
            continue
        ends = following.is_label if line.is_label else True
        if ends and following.level <= line.level:
            return False
        if following.sourced:
            return True
    return False


def _table_has_source(lines: list[_Line], number: int) -> bool:
    first = last = number
    while first > 0 and lines[first - 1].is_table:
        first -= 1
    while last + 1 < len(lines) and lines[last + 1].is_table:
        last += 1
    return any(line.sourced for line in lines[first : last + 1])


def keep_sourced(body: str, sources: list[dict[str, Any]]) -> tuple[str, list[dict[str, Any]], int]:
    """The text that has a source, the sources at their new positions, and the number of
    statements that were taken out."""
    lines = _lines(body, sources)
    kept: list[_Line] = []
    removed = 0
    for number, line in enumerate(lines):
        if not line.content:
            keep = bool(kept) and bool(kept[-1].content)
        elif line.is_table:
            keep = _table_has_source(lines, number)
        else:
            keep = line.sourced or _leads_to_source(lines, number)
            removed += not keep and not line.is_label
        if keep:
            kept.append(line)

    moved: list[dict[str, Any]] = []
    position = 0
    for line in kept:
        shift = position - line.start
        moved.extend(
            {**item, "start": item["start"] + shift, "end": item["end"] + shift}
            for item in sources
            if line.start <= item["start"] < line.end
        )
        position += line.end - line.start
    return "".join(line.text for line in kept).rstrip(), moved, removed
