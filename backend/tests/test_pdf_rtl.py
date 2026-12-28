"""Right-to-left lines that a PDF stores from left to right, as browsers write them."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from app.domains.documents.extraction.pdf_rtl import (
    first_column_first,
    reading_text,
    right_to_left,
    table_text,
)
from app.domains.documents.extraction.pdf_text import ordered_text


def _chars(shown: str, x: float = 0, y: float = 0) -> list[dict[str, Any]]:
    """One character per 10 points; ``shown`` is the line as it looks from left to right."""
    return [{"c": c, "bbox": (x + 10 * i, y, x + 10 * i + 10, y + 10)} for i, c in enumerate(shown)]


def _shown(*runs: str) -> str:
    """The line on the page: runs from left to right, right-to-left ones turned around."""
    return "".join(run[::-1] if right_to_left({"spans": [{"text": run}]}) else run for run in runs)


@pytest.mark.parametrize(
    ("runs", "text"),
    [
        (("المضخة", " ", "فحص"), "فحص المضخة"),
        ((".", "السنة", " ", "في"), "في السنة."),
        (("mm 125", " ", "الضغط"), "الضغط 125 mm"),
        (("DN 50", " ", "الأنبوب"), "الأنبوب DN 50"),
        (("North Pump", " ", "محطة"), "محطة North Pump"),
        (("12 7", " ", "رقم"), "رقم 7 12"),
        (("4,5", "  ", "رقم"), "رقم 4,5"),
        (("است", " ", "۱۲٫۵", " ", "فشار"), "فشار ۱۲٫۵ است"),
        ((")", "بالبار", "(", " ", "الضغط"), "الضغط (بالبار)"),
        (("(", "بالبار", ")", " ", "الضغط"), "الضغط (بالبار)"),
        (("المضخة", " .", "1"), "1. المضخة"),
    ],
)
def test_lines_are_read_from_the_right(runs: tuple[str, ...], text: str) -> None:
    chars = _chars(_shown(*runs))
    assert reading_text([{"chars": chars}]) == text
    # The order in the file does not count, only the places do.
    assert reading_text([{"chars": chars[::-1]}]) == text


def test_marks_and_joined_letters_keep_their_order() -> None:
    letters = _chars("م", 20)
    vowel = {"c": "\u064f", "bbox": (22, 0, 25, 10)}
    assert reading_text([{"chars": [*letters, vowel, *_chars("ن", 10)]}]) == "م\u064fن"
    # Lam and alef in one sign: the file names the alef first, without a width.
    sign = [
        {"c": "و", "bbox": (30, 0, 40, 10)}, {"c": "أ", "bbox": (30, 0, 30, 10)},
        {"c": "ل", "bbox": (20, 0, 30, 10)}, {"c": "ن", "bbox": (10, 0, 20, 10)},
    ]  # fmt: skip
    assert reading_text([{"chars": sign}]) == "ولأن"


def test_only_level_right_to_left_lines_are_read_again() -> None:
    assert right_to_left({"spans": [{"text": "فحص"}], "dir": (1.0, 0.0)})
    assert not right_to_left({"spans": [{"text": "فحص"}], "dir": (0.0, 1.0)})
    assert not right_to_left({"spans": [{"text": "Pump فحص 1"}, {"text": " station"}]})


def _page(lines: list[list[dict[str, Any]]], rotation: int = 0) -> Any:
    def get_text(kind: str, **_: Any) -> dict[str, Any]:
        found = []
        for chars in lines:
            boxes = [char["bbox"] for char in chars]
            box = (min(b[0] for b in boxes), boxes[0][1], max(b[2] for b in boxes), boxes[0][3])
            span: dict[str, Any] = (
                {"chars": chars} if kind == "rawdict" else {"text": "".join(c["c"] for c in chars)}
            )
            found.append({"bbox": box, "dir": (1.0, 0.0), "spans": [span]})
        return {"blocks": [{"type": 1, "bbox": (0, 0, 1, 1)}, {
            "type": 0, "bbox": (0, 0, 400, 400), "lines": found}]}  # fmt: skip

    rect = SimpleNamespace(width=400, height=400)
    return SimpleNamespace(rotation=rotation, rect=rect, get_text=get_text)


def test_page_text_is_in_reading_order() -> None:
    page = _page([_chars(_shown("المضخة", " ", "فحص")), _chars("Pump", 0, 50)])
    blocks, _, _ = ordered_text(page, 1, [])
    assert blocks[0].text == "فحص المضخة\nPump"


def test_cells_are_read_letter_by_letter() -> None:
    lines = [
        _chars(_shown("المياه", " ", "مضخة"), 205, 5),
        _chars(_shown("السنة"), 205, 25),
        [*_chars(_shown("في"), 285, 26)],
        _chars("mm 125", 5, 5),
    ]
    boxes = [[(0, 0, 200, 40), (200, 0, 400, 40), None]]
    rows = [["mm 125", _shown("المضخة"), None]]
    page = _page(lines)
    assert table_text(page, rows, boxes) == [["125 mm", "مضخة المياه\nفي السنة", None]]
    assert table_text(_page(lines, 90), rows, boxes) == rows
    assert table_text(page, [["Pump", None, None]], boxes) == [["Pump", None, None]]


def test_the_first_column_of_the_reader_comes_first() -> None:
    boxes = [
        [(0, 0, 10, 20), (10, 0, 30, 10), None, (30, 0, 40, 20)],
        [None, (10, 10, 20, 20), (20, 10, 30, 20), None],
    ]
    rows = [["ملاحظة", "الصيانة", None, "الجزء"], [None, "الضغط", "الفترة", None]]
    assert first_column_first(rows, boxes) == [
        ["الجزء", "الصيانة", None, "ملاحظة"],
        [None, "الفترة", "الضغط", None],
    ]
    assert first_column_first([["a", "b"]], [[(0, 0, 1, 1), (1, 0, 2, 1)]]) == [["a", "b"]]
