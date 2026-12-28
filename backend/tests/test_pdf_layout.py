"""Reading order of a PDF page: printed lines, form rows, blocks, and tables."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from app.domains.documents.extraction import page_layout, pdf_engine
from app.domains.documents.extraction.models import (
    BoundingBox,
    PageBox,
    PageExtractionResult,
    TableBlock,
    TextBlock,
    TextLine,
    page_to_section,
)
from app.domains.documents.extraction.page_content import native_content, with_repeated_header
from app.domains.documents.extraction.page_layout import (
    Placed,
    in_reading_order,
    join_form_rows,
    join_pieces,
    raised_digits,
)
from app.domains.documents.extraction.pdf_tables import (
    ContinuedTables,
    may_hold_ruled_table,
    merged_down,
    with_rows,
)
from app.domains.documents.extraction.pdf_text import ordered_text

SIZE = (1000.0, 1000.0)


def _block(*lines: tuple[str, PageBox]) -> TextBlock:
    """Lines with their boxes in points of a page of 1000 x 1000."""
    kept = tuple(TextLine(text, tuple(v / 1000 for v in box)) for text, box in lines)  # type: ignore[arg-type]
    text = "\n".join(line.text for line in kept)
    return TextBlock(1, text, BoundingBox(0, 0, 1, 1), "text", 1.0, lines=kept)


def _one(text: str, x: float, y: float, width: float = 80, height: float = 10) -> TextBlock:
    return _block((text, (x, y, x + width, y + height)))


def _table(rows: list[list[str]], box: PageBox | None = None, **values: Any) -> TableBlock:
    base = TableBlock(1, 0, 0, 0, (), "", (), None, 0.9, "test", None, page_box=box)
    return replace(with_rows(base, rows), **values)


def _texts(items: list[Placed]) -> list[str]:
    return [item.text if isinstance(item, TextBlock) else "table" for item in items]


def test_raised_digits_are_only_for_numbers() -> None:
    assert raised_digits("1") == "\u00b9" and raised_digits("2, 13") == "\u00b2, \u00b9\u00b3"
    assert raised_digits("th") == "th" and raised_digits("2024") == "2024"


def test_pieces_of_one_row_become_one_line() -> None:
    item = _block(
        ("o", (10, 10, 14, 20)), ("Close the valve", (30, 10, 120, 20)),
        ("and wait.", (30, 24, 90, 34)),
    )  # fmt: skip
    assert join_pieces(item, SIZE).text == "\u25e6 Close the valve\nand wait."
    single = _one("a", 0, 0)
    assert join_pieces(single, SIZE) is single
    two = _block(("a", (0, 0, 80, 10)), ("b", (0, 14, 80, 24)))
    assert join_pieces(two, SIZE) is two
    arabic = _block(("المضخة", (10, 10, 50, 20)), ("فحص", (60, 10, 90, 20)))
    assert join_pieces(arabic, SIZE).text == "فحص المضخة"


def test_form_rows_join_labels_and_values() -> None:
    items: list[Placed] = [
        _one("Name", 10, 10, 40), _one("Town", 10, 40, 40),
        _one("Weber", 200, 10), _one("Kiel", 200, 40),
        _table([["a"], ["b"]]), _block(("x", (10, 80, 20, 90)), ("y", (10, 95, 20, 105))),
        _one("Alone", 10, 200), _one("Three", 10, 300, 40), _one("cells", 200, 300),
        _one("here", 400, 300),
        _one("This label has far too many words", 10, 400, 40), _one("value", 200, 400),
    ]  # fmt: skip
    assert _texts(join_form_rows(items, SIZE)) == [
        "Name Weber", "Town Kiel", "table", "x\ny", "Alone", "Three", "cells", "here",
        "This label has far too many words", "value",
    ]  # fmt: skip


def test_form_rows_of_a_right_to_left_page() -> None:
    items: list[Placed] = [
        _one("الاسم", 300, 10, 40), _one("محمد", 100, 10), _one("المدينة", 300, 40, 40),
        _one("بغداد", 100, 40),
    ]  # fmt: skip
    assert _texts(join_form_rows(items, SIZE)) == ["الاسم محمد", "المدينة بغداد"]


def test_a_block_waits_for_those_above_it(monkeypatch: pytest.MonkeyPatch) -> None:
    heading, body = _one("Heading", 10, 10), _one("Body", 10, 40)
    table = _table([["a", "b"], ["c", "d"]], (0.01, 0.07, 0.2, 0.09))
    nowhere = _table([["a", "b"]])
    assert _texts(in_reading_order([body, table, heading], SIZE)) == ["Heading", "Body", "table"]
    assert in_reading_order([heading, body, nowhere], SIZE) == [heading, body, nowhere]
    assert in_reading_order([body], SIZE) == [body]
    monkeypatch.setattr(page_layout, "_MAX_ORDERED", 1)
    assert in_reading_order([body, heading], SIZE) == [body, heading]


def test_columns_run_around_a_wide_block() -> None:
    left_top, left_low = _one("L1", 10, 100, 200, 100), _one("L2", 10, 300, 200, 100)
    right_top, right_low = _one("R1", 300, 100, 200, 100), _one("R2", 300, 300, 200, 100)
    wide = _one("Figure", 10, 230, 490, 20)
    title = _one("Title", 10, 10, 490, 20)
    items: list[Placed] = [left_top, left_low, wide, right_top, right_low, title]
    # The title moves; the figure between the columns stays where the file has it.
    assert _texts(in_reading_order(items, SIZE)) == ["Title", "L1", "L2", "Figure", "R1", "R2"]


# -- the page --------------------------------------------------------------------------------


def _line(text: str, box: PageBox, flags: int = 0) -> dict[str, Any]:
    return {"bbox": box, "dir": (1.0, 0.0), "spans": [{"text": text, "flags": flags}]}


def _page(*blocks: dict[str, Any], drawings: Any = ()) -> Any:
    return SimpleNamespace(
        rotation=0,
        rect=fitz.Rect(0, 0, 1000, 1000),
        get_text=lambda *_a, **_k: {"blocks": list(blocks)},
        get_drawings=lambda: list(drawings),
    )


def _raw(box: PageBox, *lines: dict[str, Any]) -> dict[str, Any]:
    return {"type": 0, "bbox": box, "lines": list(lines)}


def test_words_of_a_table_are_not_repeated_in_the_text() -> None:
    tables = [_table([["a", "b"]], (0.1, 0.1, 0.5, 0.2)), _table([["c", "d"]])]
    page = _page(
        {"type": 1, "bbox": (0, 0, 5, 5)},
        _raw((100, 60, 300, 90), _line("Before", (100, 60, 200, 70)), _line(" ", (0, 0, 1, 1))),
        _raw(
            (100, 110, 300, 240),
            _line("a", (110, 110, 120, 120)),
            _line("b", (300, 110, 310, 120)),
            _line("After", (100, 230, 200, 240)),
        ),
        _raw((100, 130, 120, 140), _line("inside", (110, 130, 120, 140))),
    )
    blocks, placed, area = ordered_text(page, 1, tables)
    assert [block.text for block in blocks] == ["Before", "After"]
    assert [table.position for table in placed] == [2, 1] or [
        table.position for table in placed
    ] == [1, 2]
    assert area == 200 * 30 + 200 * 130


def test_note_numbers_and_symbols() -> None:
    raised = {"bbox": (0, 0, 90, 10), "spans": [
        {"text": "1", "flags": 1}, {"text": "The fee is 125", "flags": 0},
        {"text": "2", "flags": 1}, {"text": " net", "flags": 0},
    ]}  # fmt: skip
    page = _page(_raw((0, 0, 90, 30), raised, _line("\uf0b7 Item", (0, 20, 50, 30))))
    blocks, _, _ = ordered_text(page, 1, [])
    assert blocks[0].text == "1The fee is 125\u00b2 net\n\u2022 Item"


# -- ruled tables ----------------------------------------------------------------------------


def _path(*items: Any, closed: bool = False) -> dict[str, Any]:
    return {"items": list(items), "closePath": closed}


def _stroke(x0: float, y0: float, x1: float, y1: float) -> tuple[str, fitz.Point, fitz.Point]:
    return ("l", fitz.Point(x0, y0), fitz.Point(x1, y1))


@pytest.mark.parametrize(
    ("paths", "possible"),
    [
        ([], False),
        ([_path(_stroke(0, 5, 90, 5))], False),
        ([_path(_stroke(0, 5, 90, 5)), _path(_stroke(5, 0, 5, 90))], True),
        ([_path(("re", fitz.Rect(0, 0, 50, 50), 1))], True),
        (
            [_path(("re", fitz.Rect(0, 0, 50, 1), 1)), _path(("re", fitz.Rect(0, 0, 1, 50), 1))],
            True,
        ),
        ([_path(("c", None, None, None, None))], False),
        ([_path(_stroke(0, 0, 90, 0), _stroke(90, 0, 40, 50), closed=True)], True),
        ([_path(_stroke(0, 0, 90, 70))], False),
    ],
)
def test_a_ruled_table_needs_lines_in_both_directions(paths: Any, possible: bool) -> None:
    assert may_hold_ruled_table(_page(drawings=paths)) is possible


def test_labels_of_merged_cells_are_repeated() -> None:
    long = "x" * 81
    rows: list[list[str | None]] = [
        ["Region", "Town"], ["North\nwest", "Han-\nnover"], [None, "Kiel"], [long, "a"],
        [None, "b"], ["Rest", None], [None, None],
    ]  # fmt: skip
    cells: list[list[Any]] = [
        [(0, 0, 5, 10), (5, 0, 9, 10)],
        [(0, 10, 5, 30), (5, 10, 9, 20)],
        [None, (5, 20, 9, 30)],
        [(0, 30, 5, 50), (5, 30, 9, 40)],
        [None, (5, 40, 9, 50)],
        [(0, 50, 9, 60), None],
        [None, None],
    ]
    assert merged_down(rows, cells) == [
        ["Region", "Town"], ["North west", "Hannover"], ["North west", "Kiel"], [long, "a"],
        [None, "b"], ["Rest", None], [None, None],
    ]  # fmt: skip
    # A header cell over two rows stays in the first one.
    assert merged_down([["a"], [None], [None]], [[(0, 0, 5, 30)], [None], [None, (5, 20, 9, 30)]])[
        2
    ] == [None]


@pytest.mark.parametrize(
    ("body", "row", "goes_on"),
    [
        (["K-17", "Pump"], ["K-18", "Valve"], True),
        (["K-17", "Pump"], ["Seal", "Valve"], False),
        (["Seal", "Pump"], ["Ring", "Valve"], False),
    ],
)
def test_codes_show_that_a_table_goes_on(body: list[str], row: list[str], goes_on: bool) -> None:
    tables = ContinuedTables()
    tables.add(1, [_table([["Code", "Name"], body], (0.1, 0.3, 0.9, 0.95))])
    first = _table([row, row], (0.1, 0.05, 0.9, 0.3), page_number=2)
    found = tables.add(2, [first])[0]
    assert (found.json_data[0] == ("Code", "Name")) is goes_on


def _result(texts: list[str], tables: list[TableBlock]) -> PageExtractionResult:
    blocks = [_one(text, 10, 20 * index) for index, text in enumerate(texts)]
    return PageExtractionResult(
        page_number=1, text_blocks=blocks, table_blocks=tables, image_blocks=[], char_count=9,
        page_width=1000, page_height=1000, text_coverage_ratio=0.1, image_coverage_ratio=0.0,
        requires_ocr=False, warnings=[],
    )  # fmt: skip


def test_tables_stand_at_their_position() -> None:
    rows = [["a", "b"], ["1", "2"]]
    tables = [_table(rows), _table(rows, position=1), _table(rows, position=9), _table([[""]])]
    page = _result(["one", "two"], [*tables[:3], replace(tables[3], markdown=" ", position=0)])
    parts = page_to_section(page).text.split("\n\n")
    assert parts == ["one", tables[0].markdown, "two", tables[0].markdown, tables[0].markdown]
    assert native_content(page).text == page_to_section(page).text


def test_the_header_is_repeated_in_the_page_text() -> None:
    first = _table([["K-1", "Pump"], ["K-2", "Seal"]], (0.1, 0.1, 0.9, 0.2), position=0)
    first = replace(first, row_boxes=((0.1, 0.1, 0.9, 0.15), (0.1, 0.15, 0.9, 0.2)))
    whole = with_rows(first, [["Code", "Name"], *first.json_data])
    content = native_content(_result(["text"], [first]))
    with_repeated_header(content, first, whole)
    assert content.text.startswith(whole.markdown)
    assert content.blocks is not None
    assert [b["text"] for b in content.blocks][:2] == [
        "| Code | Name |\n| --- | --- |", "| K-1 | Pump |",
    ]  # fmt: skip
    before = content.text
    with_repeated_header(content, _table([["other"]]), whole)
    assert content.text == before
    content.text, content.blocks = first.markdown, None
    with_repeated_header(content, first, whole)
    assert content.text == whole.markdown


def test_the_old_layout_rules_stay_available() -> None:
    document = fitz.open()
    page = document.new_page(width=400, height=500)
    page.insert_text((50, 200), "Body of the page")
    page.insert_text((50, 100), "Heading")

    def texts(aligned: bool) -> list[str]:
        with pdf_engine.PdfExtractionStream(document.tobytes(), aligned_tables=aligned) as stream:
            return [block.text for block in next(stream.pages()).text_blocks]

    assert texts(True) == ["Heading", "Body of the page"]
    assert texts(False) == ["Body of the page", "Heading"]
