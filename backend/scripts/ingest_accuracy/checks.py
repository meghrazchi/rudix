"""What a document must give after extraction, cleaning, and chunking, and the scoring.

Every check is one statement about the finished chunks that is true or false, so a score is
a share of true statements and a failed one can be named.
"""

from __future__ import annotations

import itertools
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from scripts.ocr_benchmark.metrics import normalize

Check = tuple[str, str, Callable[["Chunks"], bool]]


@dataclass(frozen=True)
class Case:
    name: str
    file_type: str
    build: Callable[[], bytes]
    checks: tuple[Check, ...]
    language: str | None = None


def _plain(text: str) -> str:
    return normalize(text).casefold()


class Chunks:
    """The chunks of one document, normalized for comparison."""

    def __init__(self, chunks: Sequence[Any]) -> None:
        self.chunks = list(chunks)
        self.texts = [_plain(chunk.text) for chunk in self.chunks]
        self.all = " ".join(self.texts)

    def holding(self, fragment: str) -> list[int]:
        wanted = _plain(fragment)
        return [index for index, text in enumerate(self.texts) if wanted in text]

    def tables(self) -> Iterable[list[list[str]]]:
        """The rows of every table, chunk by chunk: a reader sees one chunk at a time."""
        for chunk in self.chunks:
            rows: list[list[str]] = []
            for line in [*chunk.text.split("\n"), ""]:
                cells = [_plain(cell) for cell in line.strip().strip("|").split("|")]
                if "|" in line and set("".join(cells)) - set("-: "):
                    rows.append(cells)
                elif "|" not in line and rows:
                    yield rows
                    rows = []


def text(*fragments: str) -> list[Check]:
    """Each fragment stands in one chunk without anything in between."""
    return [("text", f, lambda c, f=f: bool(c.holding(f))) for f in fragments]


def order(*fragments: str) -> list[Check]:
    """Each fragment comes after the one before it."""

    def follows(chunks: Chunks, first: str, second: str) -> bool:
        a, b = (chunks.all.find(_plain(item)) for item in (first, second))
        return 0 <= a < b

    pairs = itertools.pairwise(fragments)
    return [("order", f"{a} < {b}", lambda c, a=a, b=b: follows(c, a, b)) for a, b in pairs]


def section(heading: str, *fragments: str) -> list[Check]:
    """The heading is the innermost one of the chunk part that holds the fragment."""

    def under(chunks: Chunks, fragment: str) -> bool:
        wanted, name = _plain(fragment), _plain(heading)
        for index in chunks.holding(fragment):
            path = _plain(chunks.chunks[index].section_path or "")
            if path.split(" > ")[-1] == name:
                return True
            # Short sections share a chunk: the last heading line before the fragment counts.
            before = chunks.texts[index].partition(wanted)[0]
            others = [before.rfind(_plain(h)) for h in _HEADINGS if _plain(h) != name]
            if name in before and before.rfind(name) > max(others, default=-1):
                return True
        return False

    _HEADINGS.add(heading)
    return [("section", f"{heading} / {f}", lambda c, f=f: under(c, f)) for f in fragments]


# Headings any case names; a heading that stands closer to a fragment wins.
_HEADINGS: set[str] = set()


def cell(row: str, column: str, value: str) -> list[Check]:
    """One chunk shows the value in the row of ``row`` under the header ``column``."""

    def shown(chunks: Chunks) -> bool:
        key, name, wanted = _plain(row), _plain(column), _plain(value)
        for rows in chunks.tables():
            for number, cells in enumerate(rows):
                if key not in cells:
                    continue
                for header in rows[:number]:
                    if name in header and header.index(name) < len(cells):
                        if cells[header.index(name)] == wanted:
                            return True
        return False

    return [("cell", f"{row} / {column} = {value!r}", shown)]


def at_most(count: int, fragment: str) -> list[Check]:
    """Running lines and marks do not fill the chunks."""
    return [("noise", fragment, lambda c: c.all.count(_plain(fragment)) <= count)]


def on_page(number: int, *fragments: str) -> list[Check]:
    def there(chunks: Chunks, fragment: str) -> bool:
        return any(
            number in {region["page"] for region in chunks.chunks[index].source_regions or ()}
            for index in chunks.holding(fragment)
        )

    return [("page", f"{number}: {f}", lambda c, f=f: there(c, f)) for f in fragments]


def checks(*groups: list[Check]) -> tuple[Check, ...]:
    return tuple(check for group in groups for check in group)


@dataclass(frozen=True)
class Result:
    name: str
    passed: int
    failed: list[tuple[str, str]]


def score(case: Case, chunks: Sequence[Any]) -> Result:
    seen = Chunks(chunks)
    failed = [(kind, what) for kind, what, holds in case.checks if not holds(seen)]
    return Result(case.name, len(case.checks) - len(failed), failed)


def write(case: Case, folder: Path) -> Path:
    path = folder / f"{case.name}.{case.file_type}"
    path.write_bytes(case.build())
    return path
