"""Right-to-left lines of a PDF in the order they are read.

A PDF stores places of letters, not sentences. Browsers and some office programs write each
run of an Arabic, Persian, or Hebrew line from left to right, so the text of the file has the
words in reverse and the numbers in the wrong places. The letters are sorted by place here
and then read from right to left, with numbers and Latin words from left to right.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from typing import Any

import fitz  # type: ignore[import-untyped]

from app.domains.documents.ocr.layout import is_rtl

_RTL_LETTERS = "\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefe"
_DIGITS = "0-9\u0660-\u0669\u06f0-\u06f9"
_LATIN = rf"[^\W\d_{_RTL_LETTERS}]"
_SIGNS = r"[-_@:/.,&?=#%+'~\u066b\u066c]"
_ATOM = rf"(?:{_LATIN}|[{_DIGITS}])(?:(?:{_LATIN}|[{_DIGITS}]|{_SIGNS})*(?:{_LATIN}|[{_DIGITS}]))?"
_LEFT_TO_RIGHT = re.compile(_ATOM)
_HAS_LATIN = re.compile(_LATIN)
# "125 mm" stands on the page as "mm 125"; "DN 50" and "Pump 4" stand as they are read.
_UNIT = re.compile(r"[a-z\u00b5\u03bc][A-Za-z]{0,3}|[VAWNKJ]|Hz|[MG]W|[MG]B|Nm")
_NUMBER = re.compile(rf"[{_DIGITS}]")
_BRACKETS = str.maketrans("()[]{}\u00ab\u00bb", ")(][}{\u00bb\u00ab")
_FIRST_BRACKET = re.compile(r"[()\[\]{}\u00ab\u00bb]")
_ALEFS = "\u0622\u0623\u0625\u0627"
_LAM = "\u0644"
_SAME_PLACE = 0.01  # points
_GAP = 0.2  # of the line height


def _letters(spans: Sequence[dict[str, Any]]) -> list[str]:
    """The characters from left to right. Marks stay with the letter before them, and the
    two letters of a joined lam and alef get their order back."""
    groups: list[tuple[float, str]] = []
    edges: list[tuple[float, float, float]] = []
    joined_at: float | None = None  # place of an alef that has no width of its own
    for span in spans:
        for char in span["chars"]:
            text = str(char["c"])
            x0, _, x1, _ = char["bbox"]
            if groups and unicodedata.category(text[:1] or " ") == "Mn":
                groups[-1] = (groups[-1][0], groups[-1][1] + text)
                continue
            place = (x0 + x1) / 2
            edges.append((x0, x1, char["bbox"][3] - char["bbox"][1]))
            if text == _LAM and joined_at is not None and abs(x1 - joined_at) < _SAME_PLACE:
                alef = groups.pop()[1]
                groups += [(place, alef), (place + _SAME_PLACE, text)]
                joined_at = None
                continue
            joined_at = x0 if text in _ALEFS and x1 - x0 < _SAME_PLACE else None
            groups.append((place, text))
    # Pieces of a line that stand apart have no space between them in the file.
    edges.sort()
    end = edges[0][1] if edges else 0.0
    for x0, x1, height in edges:
        if x0 - end > _GAP * height:
            groups.append(((x0 + end) / 2, " "))
        end = max(end, x1)
    return [text for _, text in sorted(groups, key=lambda group: group[0])]


def _runs(line: str) -> list[tuple[int, int]]:
    """Where the parts of a line lie that are read from left to right."""
    runs: list[tuple[int, int]] = []
    for match in _LEFT_TO_RIGHT.finditer(line):
        start, end = match.span()
        if runs and line[runs[-1][1] : start] == " ":
            left = line[runs[-1][0] : runs[-1][1]]
            unit = _UNIT.fullmatch(left) and _NUMBER.match(match.group())
            if _HAS_LATIN.search(left) and not unit:
                runs[-1] = (runs[-1][0], end)
                continue
        runs.append((start, end))
    return runs


def reading_text(spans: Sequence[dict[str, Any]]) -> str:
    """The text of one line (spans with ``chars``), as a reader of the script reads it."""
    letters = _letters(spans)
    # One place in the string per group, so that marks move with their letter.
    line = "".join(group[0] for group in letters)
    parts: list[str] = []
    position = len(letters)
    for start, end in reversed(_runs(line)):
        parts += reversed(letters[end:position])
        parts += letters[start:end]
        position = start
    parts += reversed(letters[:position])
    text = " ".join("".join(parts).split())
    first = _FIRST_BRACKET.search(text)
    if first and first.group() in ")]}\u00bb":
        # The file names the shapes seen on the page, not the characters written.
        text = text.translate(_BRACKETS)
    return text


def right_to_left(line: dict[str, Any]) -> bool:
    """Whether a line of the page is read from right to left and printed level."""
    text = "".join(str(span.get("text", "")) for span in line["spans"])
    return tuple(line.get("dir", (1.0, 0.0))) == (1.0, 0.0) and is_rtl(text)


Rows = Sequence[Sequence[str | None]]
Boxes = Sequence[Sequence[Sequence[float] | None]]


def table_text(page: Any, rows: Rows, boxes: Boxes) -> list[list[str | None]]:
    """The cells of a ruled table, read letter by letter where the script is right-to-left."""
    result = [list(row) for row in rows]
    whole = is_rtl(" ".join(text for row in rows for text in row if text))
    turned = [
        (r, c)
        for r, row in enumerate(result)
        for c, text in enumerate(row)
        if text and boxes[r][c] and (whole or is_rtl(text))
    ]
    if not turned or page.rotation:
        return result
    lines = [
        [char for span in line["spans"] for char in span["chars"]]
        for block in page.get_text("rawdict", flags=fitz.TEXTFLAGS_BLOCKS)["blocks"]
        for line in block.get("lines", ())
    ]
    for r, c in turned:
        result[r][c] = _cell_text(lines, boxes[r][c] or ())
    return result


def _cell_text(lines: Sequence[Sequence[dict[str, Any]]], box: Sequence[float]) -> str:
    x0, y0, x1, y1 = box
    printed: list[tuple[float, float, list[dict[str, Any]]]] = []
    for line in lines:
        inside = [
            char
            for char in line
            if x0 <= (char["bbox"][0] + char["bbox"][2]) / 2 <= x1
            and y0 <= (char["bbox"][1] + char["bbox"][3]) / 2 <= y1
        ]
        if inside:
            top, bottom = inside[0]["bbox"][1], inside[0]["bbox"][3]
            printed.append(((top + bottom) / 2, bottom - top, inside))
    printed.sort(key=lambda item: item[0])
    texts: list[list[dict[str, Any]]] = []
    last = -1.0
    for middle, height, chars in printed:
        if texts and middle - last < height / 2:
            texts[-1] += chars
        else:
            texts.append(chars)
        last = middle
    return "\n".join(reading_text([{"chars": chars}]) for chars in texts)


def first_column_first(rows: Rows, boxes: Boxes) -> list[list[str | None]]:
    """The columns of a right-to-left table from right to left, as its reader sees them.

    A merged cell keeps its text in the first of its columns.
    """
    if not is_rtl(" ".join(text for row in rows for text in row if text)):
        return [list(row) for row in rows]
    count = max(len(row) for row in rows)
    edges = [
        min((box[0] for row in boxes for box in row[c : c + 1] if box), default=float("inf"))
        for c in range(count)
    ]
    result = []
    for row, own in zip(rows, boxes, strict=True):
        cells: list[list[str | None]] = []
        end = float("-inf")
        for c, text in enumerate(row):
            box = own[c]
            if box is None and edges[c] < end - 1:
                cells[-1].append(text)
                continue
            end = box[2] if box else end
            cells.append([text])
        result.append([text for cell in reversed(cells) for text in cell])
    return result
