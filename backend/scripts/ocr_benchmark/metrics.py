"""Character and word error rate, table cell F1, and label recall."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence

_MARKUP = re.compile(r"\[[^\]]*\]|[|]|(?:^|\s)-{3,}(?=\s|$)")
_BIDI = re.compile("[\u200c-\u200f\u202a-\u202e\u2066-\u2069]")


def normalize(text: str) -> str:
    """Compatibility forms, bidi marks, markup of the extractor, and white space removed."""
    text = _BIDI.sub("", unicodedata.normalize("NFKC", text))
    text = text.replace("’", "'").replace("ي", "ی").replace("ك", "ک")
    return " ".join(_MARKUP.sub(" ", text).split())


def edit_distance(left: Sequence[object], right: Sequence[object]) -> int:
    previous = list(range(len(right) + 1))
    for row, a in enumerate(left, start=1):
        current = [row]
        for column, b in enumerate(right, start=1):
            current.append(
                min(previous[column] + 1, current[-1] + 1, previous[column - 1] + (a != b))
            )
        previous = current
    return previous[-1]


def cer(truth: str, text: str) -> float:
    a, b = normalize(truth), normalize(text)
    return min(1.0, edit_distance(a, b) / max(1, len(a)))


def wer(truth: str, text: str) -> float:
    a, b = normalize(truth).split(), normalize(text).split()
    return min(1.0, edit_distance(a, b) / max(1, len(a)))


Table = Sequence[Sequence[str]]


def _cells(tables: Sequence[Table]) -> dict[tuple[int, int, int], str]:
    return {
        (index, row, column): normalize(text)
        for index, table in enumerate(tables)
        for row, cells in enumerate(table)
        for column, text in enumerate(cells)
        if normalize(text)
    }


def cell_f1(truth: Sequence[Table], found: Sequence[Table]) -> float:
    """A cell counts when table, row, column, and text are all equal."""
    expected, got = _cells(truth), _cells(found)
    if not expected or not got:
        return 0.0
    hits = sum(1 for key, text in got.items() if expected.get(key) == text)
    return 2 * hits / (len(expected) + len(got))


def label_recall(labels: Sequence[str], text: str) -> float:
    """Share of the printed labels found as whole words in the text."""
    haystack = f" {normalize(text)} "
    found = 0
    for label in labels:
        needle = re.escape(normalize(label))
        found += bool(re.search(rf"(?<!\w){needle}(?!\w)", haystack))
    return found / max(1, len(labels))
