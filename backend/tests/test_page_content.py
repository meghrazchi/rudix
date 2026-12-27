"""Final page text with line places: text layer, OCR, pictures, tables, and the page sink."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from app.core.config import settings
from app.domains.documents.extraction import pdf_engine
from app.domains.documents.extraction.models import (
    BoundingBox,
    PageExtractionResult,
    TableBlock,
    TextBlock,
    TextLine,
    page_to_section,
)
from app.domains.documents.extraction.page_content import (
    native_content,
    ocr_content,
    picture_content,
)
from app.domains.documents.extraction.pdf_tables import (
    ContinuedTables,
    is_drawing,
    page_fraction,
    tidy,
    with_rows,
)
from app.domains.documents.ocr.need import OcrNeed, is_broken_text, ocr_need
from app.domains.documents.services.ocr_service import OcrDocumentResult, OcrPageResult
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import expand_presentation_forms
from app.workers.ingestion import pages as page_parts
from app.workers.ingestion.stages import page_sink
from app.workers.ingestion.stages.page_sink import PageSink

PROSE = [
    "The maintenance team inspects every pump station twice a year.",
    "Each inspection covers the motor, the seals and the cabinet.",
]
ROWS = [["Item", "Count"], ["Red box", "12"], ["Blue box", "7"], ["Grey box", "31"]]


def _squeeze(text: str) -> str:
    return "".join(text.split())


def _extract(document: fitz.Document, *, aligned: bool = True) -> PageExtractionResult:
    with pdf_engine.PdfExtractionStream(document.tobytes(), aligned_tables=aligned) as stream:
        return next(stream.pages())


def _prose_page(rotation: int = 0) -> tuple[fitz.Document, fitz.Page]:
    document = fitz.open()
    page = document.new_page(width=400, height=500)
    for index, text in enumerate(PROSE):
        page.insert_text((40, 60 + index * 14), text)
    page.set_rotation(rotation)
    return document, page


def _matches(content: Any) -> bool:
    return _squeeze("".join(b["text"] for b in content.blocks)) == _squeeze(content.text)


def _ocr(text: str = "", *, confidence: float | None = 0.9, **values: Any) -> OcrPageResult:
    return OcrPageResult(1, text, ["eng"], "completed", None, confidence, **values)


# --- Which pages need OCR -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "broken"),
    [
        (" ".join(PROSE), False),
        ("", False),
        ("\ue001\ue002\ue003 text", True),
        ("(cid:12)(cid:7)(cid:88) ab", True),
        ("".join(chr((ord(c) - 97 + 5) % 26 + 97) if c.isalpha() else c
                 for c in " ".join(PROSE * 2).lower()), True),
        ("A-100 B-200 C-300 " * 30, False),
    ],
)  # fmt: skip
def test_is_broken_text(text: str, broken: bool) -> None:
    assert is_broken_text(text) is broken


def test_ocr_need() -> None:
    document, page = _prose_page()
    extracted = _extract(document)
    assert ocr_need(extracted, min_chars=30, pictures=True) == OcrNeed.none
    assert ocr_need(extracted, min_chars=3000, pictures=True) == OcrNeed.full
    broken = replace(extracted.text_blocks[0], text="\ue001" * 60)
    damaged = replace(extracted, text_blocks=[broken])
    assert ocr_need(damaged, min_chars=30, pictures=True) == OcrNeed.full
    page.insert_image((40, 200, 300, 400), pixmap=page.get_pixmap())
    extracted = _extract(document)
    assert ocr_need(extracted, min_chars=30, pictures=True) == OcrNeed.pictures
    assert ocr_need(extracted, min_chars=30, pictures=False) == OcrNeed.none


# --- Text layer ---------------------------------------------------------------------------


@pytest.mark.parametrize("rotation", [0, 90])
def test_native_text_is_unchanged_and_every_line_has_its_place(rotation: int) -> None:
    document, _ = _prose_page(rotation)
    extracted = _extract(document)
    content = native_content(extracted)
    assert content.text == page_to_section(extracted).text and _matches(content)
    assert [block["text"] for block in content.blocks or []] == PROSE
    x0, y0, x1, y1 = content.blocks[0]["bbox"]  # type: ignore[index]
    wide, high = x1 - x0, y1 - y0
    assert (wide > high) is (rotation == 0) and content.table_context == "\n".join(PROSE)
    if rotation == 0:
        assert (x0, y1) == pytest.approx((0.1, 0.12), abs=0.01)


def test_blocks_without_lines_use_the_block_place_or_none() -> None:
    page = _empty()
    block = TextBlock(1, "some text", BoundingBox(10, 10, 110, 30), "text")
    page = replace(page, text_blocks=[block, replace(block, text=" ")])
    assert native_content(page).blocks == [{"text": "some text", "bbox": [0.05, 0.05, 0.55, 0.15]}]
    no_place = replace(page, text_blocks=[replace(block, bbox=None)])
    assert native_content(no_place).blocks is None
    unsized = replace(page, page_width=0.0)
    assert native_content(unsized).blocks is None
    assert native_content(_empty()).blocks is None


def _empty(**values: Any) -> PageExtractionResult:
    page = PageExtractionResult(1, [], [], [], 0, 200.0, 200.0, 0.0, 0.0, True, [])
    return replace(page, **values)


def test_a_drawn_chart_is_put_together_under_a_heading() -> None:
    document, page = _prose_page()
    for index, value in enumerate(("60", "40", "20", "0")):
        page.insert_text((60, 200 + index * 40), value)
    page.insert_text((150, 335), "North")
    page.insert_text((40, 450), "A closing paragraph that is much too long to be a label.")
    extracted = _extract(document)
    content = native_content(extracted)
    assert "[Chart on page 1, printed text only]\n60" in content.text and _matches(content)
    assert content.text.index("closing") > content.text.index("North")
    assert "[Chart" not in native_content(extracted, charts=False).text


# --- Tables of the text layer -------------------------------------------------------------


def _table_document(rows: list[list[str]], *, top: float = 200, ruled: bool = False,
                    document: fitz.Document | None = None) -> fitz.Document:  # fmt: skip
    if document is None:
        document, _ = _prose_page()
    page = document[-1]
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            page.insert_text((44 + c * 100, top + 14 + r * 20), text)
    if ruled:
        right, bottom = 40 + 100 * len(rows[0]), top + 20 * len(rows)
        for r in range(len(rows) + 1):
            page.draw_line((40, top + r * 20), (right, top + r * 20))
        for c in range(len(rows[0]) + 1):
            page.draw_line((40 + c * 100, top), (40 + c * 100, bottom))
    return document


@pytest.mark.parametrize("ruled", [True, False])
def test_tables_have_a_place_for_every_row(ruled: bool) -> None:
    content = native_content(_extract(_table_document(ROWS, ruled=ruled)))
    (table,) = content.tables
    assert [list(row) for row in table.json_data] == ROWS and len(table.row_boxes) == 4
    assert _matches(content) and content.blocks is not None
    assert content.blocks[2]["text"] == "| Item | Count |\n| --- | --- |"
    assert content.blocks[3]["bbox"][1] > content.blocks[2]["bbox"][1]


def test_tables_without_rows_or_row_places_use_the_table_place() -> None:
    place = (0.1, 0.2, 0.9, 0.4)
    single = replace(_table(ROWS, page_box=place), markdown="| one line |")
    without = replace(_table(ROWS[:2], page_box=place), row_boxes=())
    empty = replace(single, markdown=" ")
    content = native_content(_empty(table_blocks=[single, without, empty]))
    assert [block["bbox"] for block in content.blocks or []] == [list(place)] * 3


def test_a_picture_skips_parts_without_a_place() -> None:
    page = _empty(text_blocks=[TextBlock(1, "unplaced", None, "text")])
    content = picture_content(page, _ocr(pictures=[_picture([0.1, 0.1, 0.4, 0.4])]))
    assert content.text.endswith("from picture") and content.blocks is None


def test_aligned_tables_are_off_by_default() -> None:
    assert _extract(_table_document(ROWS), aligned=False).table_blocks == []


def test_text_beside_a_table_in_one_block_is_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    lines = (
        TextLine("inside", (0.1, 0.1, 0.2, 0.12)),
        TextLine("outside", (0.1, 0.5, 0.2, 0.52)),
    )
    raw = (20.0, 20.0, 40.0, 104.0, "inside\noutside\n", 0, 0)
    inner = (20.0, 20.0, 40.0, 24.0, "inside\n", 1, 0)
    monkeypatch.setattr(
        pdf_engine, "_blocks_with_lines", lambda _: [(raw, lines), (inner, lines[:1])]
    )
    page: Any = SimpleNamespace(rotation=0, rect=fitz.Rect(0, 0, 200, 200))
    tables = [fitz.Rect(150, 150, 160, 160), fitz.Rect(10, 10, 60, 40)]
    blocks, _, _ = pdf_engine._extract_text_blocks(page, 1, excluded_rects=tables, by_line=True)
    assert [block.text for block in blocks] == ["outside"]


def test_text_blocks_of_joins_lines() -> None:
    document, _ = _prose_page()
    assert [b[4] for b in pdf_engine.text_blocks_of(document[0])] == ["\n".join(PROSE) + "\n"]


def _table(rows: list[list[str]], **values: Any) -> TableBlock:
    base = TableBlock(1, 0, 0, 0, (), "", (), None, 0.9, "test", None)
    boxes = tuple((0.1, 0.1 * r, 0.9, 0.1 * r + 0.1) for r in range(len(rows)))
    return replace(with_rows(base, rows), row_boxes=boxes, **values)


def test_tidy_joins_a_two_row_header() -> None:
    rows = [["Region", "2024", ""], ["", "Plan", "Real"], ["North", "1", "2"]]
    table = tidy(_table(rows))
    assert table.json_data[0] == ("Region", "2024 Plan", "2024 Real") and table.row_count == 2
    assert table.row_boxes[0] == pytest.approx((0.1, 0.0, 0.9, 0.2))
    assert tidy(replace(_table(rows), row_boxes=())).row_boxes == ()
    plain = _table(ROWS)
    assert tidy(plain) is plain
    uneven = replace(plain, json_data=(("a",), ("b", "c")))
    assert tidy(uneven) is uneven


def test_grid_lines_without_text_are_a_drawing() -> None:
    assert is_drawing(_table([["", "", "", ""], ["", "", "", "x"]]))
    assert not is_drawing(_table(ROWS))


def test_page_fraction_of_a_rotated_page() -> None:
    page = fitz.open().new_page(width=200, height=100)
    assert page_fraction(page, (0, 0, 20, 50)) == (0, 0, 0.1, 0.5)
    page.set_rotation(90)
    assert page_fraction(page, (0, 0, 20, 50)) == (0.5, 0, 1, 0.1)


def test_a_continued_table_gets_its_header_again() -> None:
    first = _table(ROWS, page_box=(0.1, 0.5, 0.9, 0.95))
    second = _table([["Green", "4"], ["Pink", "5"]], page_box=(0.1, 0.05, 0.9, 0.2), page_number=2)
    other = _table([["x", "y"], ["1", "2"]], page_box=(0.1, 0.5, 0.9, 0.6), page_number=2)
    tables = ContinuedTables()
    assert tables.add(1, [first]) == [first]
    joined = tables.add(2, [other, second])
    assert joined[1].json_data == (("Item", "Count"), ("Green", "4"), ("Pink", "5"))
    assert joined[0] is other
    for changes in (
        {"page_number": 3},
        {"page_box": None},
        {"page_box": (0.1, 0.4, 0.9, 0.6)},
        {"page_box": (0.3, 0.05, 0.9, 0.2)},
        {"json_data": first.json_data},
        {"json_data": (("Name", "City"), ("Pink", "5"))},
        {"col_count": 3},
    ):
        tables = ContinuedTables()
        tables.add(1, [first])
        changed = replace(second, **changes)  # type: ignore[arg-type]
        assert tables.add(changed.page_number, [changed]) == [changed]
    assert ContinuedTables().add(1, []) == []


# --- OCR results --------------------------------------------------------------------------


OCR_TABLE = {"rows": ROWS, "row_boxes": [[0, 0, 1, 0.1]] * 4, "bbox": [0, 0, 1, 0.4],
             "confidence": 0.8}  # fmt: skip


def test_ocr_replaces_an_empty_page() -> None:
    blocks = [{"text": "read", "bbox": [0, 0, 1, 1]}]
    content = ocr_content(_empty(), _ocr("read ", blocks=blocks, tables=[OCR_TABLE]), min_chars=30)
    assert content.text == "read" and content.blocks == blocks and content.ocr_tables == 1
    (table,) = content.tables
    assert table.extraction_engine == "tesseract" and table.confidence == 0.8
    assert table.bbox == BoundingBox(0, 0, 200, 80) and table.row_count == 4
    # PyMuPDF's engine gives text only.
    assert ocr_content(_empty(), _ocr("read"), min_chars=30).blocks is None


def test_a_text_layer_is_only_replaced_by_a_clear_result() -> None:
    page = _empty(text_blocks=[TextBlock(1, "x" * 40, None, "text")], char_count=40)
    clear = " ".join(PROSE)
    assert ocr_content(page, _ocr(clear), min_chars=30).text == clear
    assert ocr_content(page, _ocr(clear, confidence=None), min_chars=30).text == clear
    for result in (
        _ocr(clear, confidence=0.3),
        _ocr("\ue001" * 50),
        _ocr(" "),
        replace(_ocr(clear), status="failed"),
    ):
        assert ocr_content(page, result, min_chars=30).text == "x" * 40


def _with_image(box: tuple[float, float, float, float]) -> PageExtractionResult:
    document, page = _prose_page()
    page.insert_text((40, 460), "A last paragraph below the picture of the page.")
    page.insert_image(box, pixmap=page.get_pixmap(dpi=20), keep_proportion=False)
    return _extract(document)


def _picture(box: list[float], *, chart: bool = False, tables: Any = ()) -> dict[str, Any]:
    part = [{"text": "from picture", "bbox": box}]
    return {"bbox": box, "parts": [part], "tables": list(tables), "chart": chart}


@pytest.mark.parametrize("chart", [True, False])
def test_the_text_of_a_picture_stands_at_its_place(chart: bool) -> None:
    page = _with_image((40, 200, 200, 300))
    picture = _picture([0.1, 0.4, 0.5, 0.6], chart=chart, tables=[OCR_TABLE])
    content = picture_content(page, _ocr(pictures=[picture]))
    heading = "" if chart else "[Text of a picture on page 1]\n"
    assert content.text.split("\n\n")[1] == heading + "from picture"
    assert "[Image" not in content.text and _matches(content) and content.ocr_tables == 1


def test_pages_without_picture_text_keep_the_text_layer() -> None:
    page = _with_image((40, 200, 200, 300))
    native = page_to_section(page).text
    assert picture_content(page, None).text == native
    assert picture_content(page, _ocr()).text == native
    unplaced = replace(page, text_blocks=[TextBlock(1, "text without a place", None, "text")])
    result = picture_content(unplaced, _ocr(pictures=[_picture([0.1, 0.4, 0.5, 0.6])]))
    assert "from picture" not in result.text


def test_a_stamp_on_a_scan_goes_to_its_height() -> None:
    page = _with_image((0, 0, 400, 500))
    picture = _picture([0, 0, 1, 1])
    picture["parts"] = [
        [{"text": "scan top", "bbox": [0.1, 0.02, 0.9, 0.04]}],
        [{"text": "scan middle", "bbox": [0.1, 0.5, 0.9, 0.6]}],
    ]
    content = picture_content(page, _ocr(pictures=[picture]))
    order = ["scan top", PROSE[0], "scan middle", "A last"]
    assert sorted(order, key=content.text.index) == order


def test_a_picture_below_all_text_comes_last() -> None:
    page = _with_image((40, 470, 200, 495))
    content = picture_content(page, _ocr(pictures=[_picture([0.1, 0.94, 0.5, 0.99])]))
    assert content.text.endswith("from picture")


def test_a_page_without_text_layer_blocks_accepts_pictures() -> None:
    page = _empty(text_blocks=[])
    content = picture_content(page, _ocr(pictures=[_picture([0.1, 0.1, 0.4, 0.4])]))
    assert content.text.endswith("from picture")


# --- Page sink ----------------------------------------------------------------------------


class _Writer:
    def __init__(self) -> None:
        self.records: dict[int, dict[str, Any]] = {}
        self.slots = 0

    def reserve(self) -> int:
        self.slots += 1
        return self.slots

    async def add(self, record: dict[str, Any], *, slot: int | None = None) -> None:
        self.records[slot or self.reserve()] = record

    async def flush(self) -> None:
        return None


@pytest.fixture
def sink(monkeypatch: pytest.MonkeyPatch) -> PageSink:
    monkeypatch.setattr(page_sink, "choose_recognizer", lambda _: "tesseract")
    monkeypatch.setattr(settings, "ocr_read_pictures", True)
    result = PageSink(SimpleNamespace(), defer_ocr_candidates=True)  # type: ignore[arg-type]
    result.writer = _Writer()  # type: ignore[assignment]
    return result


def _numbered(page: PageExtractionResult, number: int) -> PageExtractionResult:
    return replace(page, page_number=number)


async def test_the_sink_writes_pages_in_order(sink: PageSink) -> None:
    text = _extract(_table_document(ROWS))
    pages = [
        text,
        _numbered(_with_image((40, 200, 200, 300)), 2),
        _numbered(_empty(page_width=400, page_height=500), 3),
        _numbered(_empty(), 4),
    ]
    for page in pages:
        await sink.add(page_to_section(page), {}, page)
    records = sink.writer.records  # type: ignore[attr-defined]
    assert list(records) == [1] and sink.picture_pages == [2]
    assert [item.char_count < sink.min_chars for item in sink.stats] == [False, False, True, True]
    done = OcrDocumentResult("completed", [replace(_ocr("scanned", tables=[OCR_TABLE]),
                                                   page_number=3)], 1, ["eng"])  # fmt: skip
    pictures = OcrDocumentResult(
        "completed",
        [replace(_ocr(pictures=[_picture([0.1, 0.4, 0.5, 0.6])]), page_number=2)],
        1,
        ["eng"],
    )
    await sink.write_deferred(done, pictures)
    assert [records[slot]["page_number"] for slot in sorted(records)] == [1, 2, 3, 4]
    assert records[1]["blocks"] and records[1]["tables"] and records[1]["table_context"]
    assert "from picture" in records[2]["text"]
    assert records[3]["text"] == "scanned" and "blocks" not in records[3]
    assert records[3]["tables"][0]["extraction_engine"] == "tesseract" and sink.ocr_tables == 1
    assert records[4]["text"] == "" and sink.deferred == []
    assert sink.fingerprint().counts["pages"] == 4


async def test_the_sink_without_page_places(sink: PageSink) -> None:
    await sink.add(
        ExtractedSection(1, "long enough " * 5, 60), {"tables": [{"caption": "\ufb01x"}]}
    )
    await sink.add(ExtractedSection(2, "", 0), {})
    done = OcrDocumentResult("completed", [replace(_ocr("scanned"), page_number=2)], 1, ["eng"])
    await sink.write_deferred(done)
    first, second = sink.writer.records.values()  # type: ignore[attr-defined]
    assert first["tables"] == [{"caption": "fix"}] and second["text"] == "scanned"
    await sink.add(ExtractedSection(3, "", 0), {})
    await sink.write_deferred(None)
    assert sink.writer.records[3]["text"] == ""  # type: ignore[attr-defined]


async def test_a_file_that_ocr_cannot_help_is_written_at_once(monkeypatch: Any) -> None:
    sink = PageSink(SimpleNamespace(), defer_ocr_candidates=False)  # type: ignore[arg-type]
    sink.writer = _Writer()  # type: ignore[assignment]
    await sink.add(ExtractedSection(1, "", 0), {"rank": 1, "tags": ("a",)})
    assert sink.writer.records[1] == {  # type: ignore[attr-defined]
        "page_number": 1, "text": "", "char_count": 0, "rank": 1, "tags": ["a"],
    }  # fmt: skip


async def test_ligatures_become_letters_everywhere(sink: PageSink) -> None:
    line = TextLine("\ufb01nancial o\ufb03ce report of the year", (0.1, 0.1, 0.5, 0.2))
    block = TextBlock(1, line.text, BoundingBox(20, 20, 100, 40), "text", lines=(line,))
    page = _empty(text_blocks=[block], char_count=len(line.text))
    await sink.add(page_to_section(page), {}, page)
    (record,) = sink.writer.records.values()  # type: ignore[attr-defined]
    assert record["text"] == "financial office report of the year" == record["blocks"][0]["text"]
    assert record["char_count"] == len(record["text"])


def test_expand_presentation_forms() -> None:
    assert expand_presentation_forms("\ufee3\ufea4\ufe8e m\u00b2 \u2460") == "محا m\u00b2 \u2460"


def test_an_oversize_page_loses_its_places_before_its_text(monkeypatch: Any) -> None:
    monkeypatch.setattr(settings, "ingest_artifact_max_part_bytes", 400)
    text = " ".join(str(n * 7919) for n in range(30))
    blocks = [
        {"text": str(n * 104729), "bbox": [n / 97, n / 89, n / 83, n / 79]} for n in range(60)
    ]
    record = {"page_number": 1, "text": text, "blocks": blocks}
    assert page_parts._split_page(record) == [{"page_number": 1, "text": text}]


def test_table_places_survive_storage() -> None:
    table = _table(ROWS, page_box=(0.1, 0.2, 0.3, 0.4))
    data = page_parts.table_to_dict(table)
    assert page_parts.table_from_dict(data) == table
    old = {k: v for k, v in data.items() if k not in ("page_box", "row_boxes")}
    restored = page_parts.table_from_dict(old)
    assert restored.page_box is None and restored.row_boxes == ()
