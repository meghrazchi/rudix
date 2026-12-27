"""Reading order, tables, and charts from words with places; needs no Tesseract."""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pytest

from app.domains.documents.ocr import leftover
from app.domains.documents.ocr.charts import _value, find_chart
from app.domains.documents.ocr.layout import (
    Line,
    engine_lines,
    is_rtl,
    make_line,
    mean_confidence,
    paragraphs,
    printed_upwards,
    reading_order,
)
from app.domains.documents.ocr.page_image import Rulings
from app.domains.documents.ocr.tables import (
    aligned_tables,
    flatten_header,
    ruled_boxes,
    ruled_table,
    same_header,
)
from app.domains.documents.ocr.tesseract_cli import RAW_LINE, SINGLE_BLOCK, Word


def word(text: str, x: float, y: float, *, line: int = 0, conf: float = 0.9) -> Word:
    return Word(text, (x, y, x + 6 * len(text), y + 10), conf, (line,))


def row(y: float, *cells: tuple[float, str]) -> list[Word]:
    words = []
    for x, text in cells:
        for part in text.split():
            words.append(word(part, x, y))
            x += 6 * len(part) + 4
    return words


def line(text: str, x: float, y: float, width: float | None = None) -> Line:
    return Line(text, (x, y, x + (width or 6 * len(text)), y + 10), 0.9)


# --- Layout -------------------------------------------------------------------------------


def test_engine_lines_are_divided_at_wide_gaps() -> None:
    assert engine_lines([]) == []
    words = [word("left", 0, 0), word("part", 30, 0), word("right", 200, 0)]
    assert [item.text for item in engine_lines(words)] == ["left part", "right"]
    # Right-to-left words come in logical order: each further left than the last.
    rtl = [word("w1", 300, 0), word("w2", 284, 0), word("w3", 100, 0)]
    assert [item.text for item in engine_lines(rtl)] == ["w1 w2", "w3"]


def test_mean_confidence_counts_letters() -> None:
    assert mean_confidence([]) == 0.0
    assert mean_confidence([word("abcd", 0, 0, conf=1.0), word(".", 0, 0, conf=0.0)]) == 0.8


def test_reading_order_of_columns_between_wide_lines() -> None:
    left = [line(f"l{n}", 0, 20 + n * 14, 90) for n in range(3)]
    right = [line(f"r{n}", 120, 21 + n * 14, 90) for n in range(3)]
    title, foot = line("title", 0, 0, 210), line("foot", 0, 80, 210)
    mixed = [foot, right[0], left[0], right[1], left[1], left[2], right[2], title]
    names = [item.text for item in reading_order(mixed)]
    assert names == ["title", "l0", "l1", "l2", "r0", "r1", "r2", "foot"]
    assert reading_order([title]) == [title]


def test_reading_order_of_right_to_left_columns() -> None:
    lines = [line("سطر", x, 20 + n * 14, 90) for x in (0, 120) for n in range(3)]
    assert [item.box[0] for item in reading_order(lines)] == [120] * 3 + [0] * 3
    pair = [line("يسار", 0, 0), line("يمين", 60, 0)]
    assert [item.text for item in reading_order(pair)] == ["يمين", "يسار"]
    assert not is_rtl("12") and is_rtl("متن 12")


def test_paragraphs_split_at_distance_and_column() -> None:
    assert paragraphs([]) == []
    lines = [line("a", 0, 0), line("b", 0, 12), line("c", 0, 50), line("d", 90, 0)]
    assert [[i.text for i in part] for part in paragraphs(lines)] == [["a", "b"], ["c"], ["d"]]


def test_printed_upwards_needs_a_stack_of_characters() -> None:
    stack = [word(char, 5, 10 * n) for n, char in enumerate("abcde")]
    other = [word("x", 90, 0), word("words", 5, 200)]
    assert printed_upwards([*other, *stack]) == stack


# --- Tables -------------------------------------------------------------------------------


def _grid(xs: Sequence[int], ys: Sequence[int]) -> Rulings:
    return Rulings([(y, xs[0], xs[-1]) for y in ys], [(x, ys[0], ys[-1]) for x in xs])


def test_ruled_table_with_merged_cells() -> None:
    rulings = _grid((0, 100, 200), (0, 20, 40, 60))
    rulings.vertical[1] = (100, 20, 60)  # the first row is one merged cell
    rulings.horizontal[2] = (40, 100, 200)  # rows two and three share the first column
    words = [word("Head", 120, 5), word("both", 10, 45), word("1", 110, 25), word("2", 110, 45)]
    (area,) = ruled_boxes(rulings)
    grid = ruled_table(area, rulings, words)
    assert grid is not None and grid.rows == [["Head", ""], ["both", "1"], ["", "2"]]
    assert grid.box == (0, 0, 200, 60) and len(grid.row_boxes) == 3


def test_right_to_left_table_starts_with_its_right_column() -> None:
    rulings = _grid((0, 100, 200), (0, 20, 40))
    words = [word("المدينة", 110, 5), word("سكان", 10, 5), word("دمشق", 110, 25), word("9", 10, 25)]
    grid = ruled_table((0, 0, 200, 40), rulings, words)
    assert grid is not None and grid.rows == [["المدينة", "سكان"], ["دمشق", "9"]]


def test_frames_and_empty_grids_are_no_tables() -> None:
    assert ruled_boxes(_grid((0, 200), (0, 100))) == []
    alone = Rulings([(50, 0, 40)], [(300, 0, 100)])
    assert ruled_boxes(alone) == []
    rulings = _grid((0, 100, 200), (0, 20, 40))
    assert ruled_table((0, 0, 200, 40), rulings, []) is None
    assert ruled_table((0, 0, 200, 40), _grid((0, 200), (0, 40)), [word("a", 5, 5)]) is None
    one_row = [word("a", 5, 5), word("b", 110, 5)]
    assert ruled_table((0, 0, 200, 40), rulings, one_row) is None


def test_two_grids_on_a_page() -> None:
    first, second = _grid((0, 50, 90), (0, 20, 22, 40)), _grid((200, 250, 290), (0, 20, 40))
    both = Rulings(first.horizontal + second.horizontal, first.vertical + second.vertical)
    assert sorted(box[0] for box in ruled_boxes(both)) == [0, 200]


def test_aligned_table_with_numbers() -> None:
    words = [
        *row(0, (0, "Just a line of running text above the table")),
        *row(20, (0, "Item"), (120, "Count")),
        *row(34, (0, "Red box"), (120, "12")),
        *row(48, (0, "Blue"), (120, "7")),
        *row(100, (0, "far"), (120, "9")),
    ]
    (grid,) = aligned_tables(words)
    assert grid.rows == [["Item", "Count"], ["Red box", "12"], ["Blue", "7"]]
    assert aligned_tables([]) == []


def test_aligned_words_without_numbers_need_three_short_columns() -> None:
    names = [(0, "alpha"), (100, "beta"), (200, "gamma")]
    assert len(aligned_tables([w for y in (0, 14, 28) for w in row(y, *names)])) == 1
    assert aligned_tables([w for y in (0, 14, 28) for w in row(y, *names[:2])]) == []
    assert aligned_tables([w for y in (0, 14) for w in row(y, *names)]) == []
    prose = [(0, "words that fill a column"), (180, "words of the next one"), (340, "and a third")]
    assert aligned_tables([w for y in (0, 14, 28) for w in row(y, *prose)]) == []


def test_sparse_rows_are_no_table() -> None:
    rows = [row(14 * n, (60 * n, "a"), (60 * n + 30, "4")) for n in range(4)]
    assert aligned_tables([w for words in rows for w in words]) == []


def test_a_row_across_the_columns_ends_the_table() -> None:
    cells = [w for y in (0, 14, 28) for w in row(y, (0, "a"), (60, "b"), (120, "3"))]
    words = [*cells, *row(42, (0, "one long text over the columns"), (220, "x"))]
    (grid,) = aligned_tables(words)
    assert len(grid.rows) == 3


def test_flatten_header() -> None:
    body = ["North", "1", "2", "3", "4"]
    merged = [["Region", "2024", "", "2025", ""], ["", "Plan", "Real", "Plan", "Real"], body]
    flat = ["Region", "2024 Plan", "2024 Real", "2025 Plan", "2025 Real"]
    assert flatten_header(merged) == [flat, body]
    for rows in (
        merged[:2],
        [["a", "b"]] * 3,
        [["a", "b", "c"], *merged[1:]],
        [merged[0], ["", "7", "Real", "Plan", "Real"], body],
        [["Region", "2024", "", "2025", ""], ["", "Plan", "", "Plan", ""], body],
        [merged[0], ["x", "Plan", "Real", "Plan", "Real"], body],
        [*merged[:2], ["a", "b", "c", "d", "e"]],
    ):
        assert flatten_header(rows) is rows
    spanning = [["Region", "2024", ""], ["", "Plan", "Real"], ["North", "1", "2"]]
    assert flatten_header(spanning)[0] == ["Region", "2024 Plan", "2024 Real"]
    assert same_header(["A  b"], ["a B"]) and not same_header(["a"], ["b"])


# --- Charts -------------------------------------------------------------------------------


def test_chart_with_axis_title_and_caption() -> None:
    lines = [
        line("A sentence about something else that ends here.", 0, 0),
        line("Water use", 100, 60),
        *(line(str(value), 50, 100 + 30 * n) for n, value in enumerate((60, 40, 20, 0))),
        line("North", 80, 210),
        line("legend", 220, 150),
        line("Figure 3: Use in four districts of the town, measured.", 60, 235),
        line("Next paragraph of the page with many more words in it.", 60, 300),
        line("aside", 500, 400),
    ]
    chart = find_chart(lines)
    assert chart is not None and chart.caption == lines[8].text
    assert chart.lines == tuple(range(1, 9))


def test_chart_ticks_may_be_the_first_word_of_a_line() -> None:
    ticks = [make_line([word(str(v), 0, 40 * n), word("bar", 60, 40 * n)])
             for n, v in enumerate((30, 20, 10))]  # fmt: skip
    chart = find_chart(ticks)
    assert chart is not None and chart.caption is None and len(chart.lines) == 3


def test_numbers_that_are_no_axis() -> None:
    assert find_chart([line("text", 0, 0)]) is None
    rising = [line(str(v), 0, 40 * n) for n, v in enumerate((1, 2, 3))]
    assert find_chart(rising) is None
    uneven = [line(str(v), 0, y) for v, y in ((30, 0), (20, 40), (10, 150))]
    assert find_chart(uneven) is None
    listing = [line(str(v), 0, 12 * n) for n, v in enumerate((3, 2, 1))]
    assert find_chart(listing) is None


@pytest.mark.parametrize(
    ("text", "value"),
    [("1,250", 1250.0), ("2.5%", 2.5), ("-4", -4.0), ("\u22124", -4.0), ("x", None),
     ("12.34.5", None), ("1.234,5", 1234.5),
     ("123.456789.5", None)],
)  # fmt: skip
def test_tick_values(text: str, value: float | None) -> None:
    assert _value(text) == value


# --- Second look --------------------------------------------------------------------------


def _ink(*boxes: tuple[int, int, int, int]) -> np.ndarray:
    pixels = np.full((400, 400), 255, dtype=np.uint8)
    for x0, y0, x1, y1 in boxes:
        pixels[y0:y1, x0:x1:2] = 0  # half filled, like letters
    return pixels


def test_unread_pieces_finds_what_no_word_covers() -> None:
    letters = [(200, 100 + 12 * n, 210, 110 + 12 * n) for n in range(5)]  # printed upwards
    pixels = _ink((20, 20, 52, 30), (100, 20, 110, 30), (300, 300, 390, 390), (20, 60, 22, 61),
                  *letters)  # fmt: skip
    pixels[200:210, 20:30] = 0  # a solid square of a legend
    pieces = leftover.unread_pieces(pixels, [word("known", 22, 20)], dpi=72)
    boxes = {(piece.box[:2], piece.upright) for piece in pieces}
    assert boxes == {((100, 20), True), ((200, 100), False)}
    assert leftover.unread_pieces(np.full((90, 90), 255, dtype=np.uint8), [], dpi=72) == []


def test_split_stops_at_a_depth() -> None:
    mask = np.ones((4, 4), dtype=np.bool_)
    mask[1:3] = False
    assert len(leftover._split(mask, 0, 0, 1.0, depth=6)) == 2


def test_read_pieces_places_words_on_the_page() -> None:
    pixels = _ink((100, 20, 130, 30), (200, 100, 210, 160), (20, 200, 90, 210), (20, 300, 90, 310))
    flat = leftover.Piece((100, 20, 130, 30), True)
    turned = leftover.Piece((200, 100, 210, 160), False)
    ignored = leftover.Piece((20, 200, 90, 210), True)
    unclear = leftover.Piece((20, 300, 90, 310), True)
    calls = []

    def read(cut: np.ndarray, mode: int) -> list[Word]:
        calls.append(mode)
        if mode == SINGLE_BLOCK:
            ys = [int(y) for y in np.flatnonzero((cut < 128).any(axis=1))]
            tops = [y for y in ys if y - 1 not in ys]
            left = round(72 / 5)
            return [
                Word("42", (left, tops[0], left + 34, tops[0] + 14), 0.9),
                Word("up", (left, tops[1], left + 64, tops[1] + 14), 0.9),
                Word("bad", (left, tops[2], left + 9, tops[2] + 9), 0.2),
                Word("off", (0, 9000, 5, 9009), 0.9),
            ]
        return [Word("raw", (12, 12, 40, 22), 0.9 if len(calls) == 2 else 0.1)]

    found = leftover.read_pieces(pixels, [flat, turned, ignored, unclear], dpi=72, read=read)
    assert calls == [SINGLE_BLOCK, RAW_LINE, RAW_LINE]
    assert [[w.text for w in words] for words in found] == [["42"], ["up"], ["raw"]]
    for words, piece in zip(found, (flat, turned, ignored), strict=True):
        x0, y0, x1, y1 = words[0].box
        a0, b0, a1, b1 = piece.box
        assert a0 - 5 <= x0 < x1 <= a1 + 5 and b0 - 5 <= y0 < y1 <= b1 + 5
