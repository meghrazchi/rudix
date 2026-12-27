"""The page recognizer with a scripted Tesseract: when it looks again, and what it reports."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import fitz  # type: ignore[import-untyped]
import numpy as np
import pytest

from app.domains.documents.ocr import page_reader, pictures, recognizer
from app.domains.documents.ocr import tesseract_cli as cli
from app.domains.documents.ocr.recognizer import PageRecognizer, Recognized, _replace
from app.domains.documents.ocr.tesseract_cli import AUTO, SINGLE_BLOCK, Word
from app.domains.documents.services import ocr_service
from app.domains.documents.services.ocr_service import OcrJob, choose_recognizer, run_ocr

ENGLISH = [
    "The state of the pump is checked for the report",
    "and the results of this test are kept by the office",
]
INSTALLED = frozenset({"eng", "deu", "ara", "fas"})


class Tesseract:
    """Answers with the text layer of the page, at the resolution it is asked for."""

    def __init__(self, page: fitz.Page) -> None:
        self.page = page
        self.runs: list[tuple[int, tuple[str, ...], int]] = []
        self.confidence: Callable[[int], float] = lambda _: 0.95
        self.orientation: cli.Orientation | None = None
        self.second_look: Callable[[int], list[Word]] = lambda _: []
        self.text: Callable[[int, str], str] = lambda _, text: text

    def words(self, dpi: float, confidence: float) -> list[Word]:
        scale = dpi / 72
        return [
            Word(
                self.text(len(self.runs), text),
                (x0 * scale, y0 * scale, x1 * scale, y1 * scale),
                confidence,
                (block, line),
            )
            for x0, y0, x1, y1, text, block, line, _ in self.page.get_text("words")
        ]

    def recognize(self, pixels: Any, *, languages: list[str], dpi: float, mode: int = AUTO,
                  timeout: Any = None, folder: Any = None) -> list[Word]:  # fmt: skip
        self.runs.append((mode, tuple(languages), round(dpi)))
        if mode == AUTO:
            return self.words(dpi, self.confidence(sum(run[0] == AUTO for run in self.runs)))
        return self.second_look(len(self.runs))

    @property
    def pages(self) -> list[tuple[tuple[str, ...], int]]:
        return [(languages, dpi) for mode, languages, dpi in self.runs if mode == AUTO]


def _document(lines: list[str] = ENGLISH) -> fitz.Page:
    page = fitz.open().new_page(width=400, height=300)
    for index, text in enumerate(lines):
        page.insert_text((40, 60 + 16 * index), text)
    return page


@pytest.fixture
def tesseract(monkeypatch: pytest.MonkeyPatch) -> Tesseract:
    fake = Tesseract(_document())
    monkeypatch.setattr(cli, "recognize", fake.recognize)
    monkeypatch.setattr(cli, "detect_orientation", lambda *_, **__: fake.orientation)
    monkeypatch.setattr(cli, "installed_languages", lambda: INSTALLED)
    return fake


def _read(fake: Tesseract, *, languages: list[str] | None = None, max_dpi: int = 200,
          **options: Any) -> Recognized:  # fmt: skip
    fixed = options.pop("fixed", False)
    reader = PageRecognizer(languages or ["eng"], max_dpi=max_dpi, fixed_languages=fixed)
    return reader.read(fake.page, **options)


def test_a_clean_page_is_recognized_once(tesseract: Tesseract) -> None:
    result = _read(tesseract, max_dpi=300, scan_dpi=150)
    assert tesseract.runs == [(AUTO, ("eng",), 200)]
    assert result.text == "\n".join(ENGLISH) and result.confidence == 0.95
    blocks = result.parts[0]
    assert [block.text for block in blocks] == ENGLISH  # one block per printed line
    word = tesseract.page.get_text("words")[0]
    assert blocks[0].box[:2] == pytest.approx((word[0] / 400, word[1] / 300), abs=0.001)


def test_a_page_with_hardly_any_ink_is_not_recognized(tesseract: Tesseract) -> None:
    tesseract.page = _document(["."])
    result = _read(tesseract)
    assert tesseract.runs == [] and not result.parts and result.blank


def test_the_upside_down_reading_wins_when_it_is_surer(tesseract: Tesseract) -> None:
    tesseract.confidence = lambda run: 0.3 if run == 1 else 0.9
    tesseract.orientation = cli.Orientation(180, "Latin")
    assert _read(tesseract).confidence == 0.9
    assert tesseract.pages == [(("eng",), 200)] * 2


def test_arabic_is_tried_for_an_arabic_page(tesseract: Tesseract) -> None:
    tesseract.confidence = lambda run: 0.3 if run == 1 else 0.9
    tesseract.orientation = cli.Orientation(0, "Arabic")
    assert _read(tesseract, languages=["deu"]).languages == ["eng"]  # the words are English
    assert [languages for languages, _ in tesseract.pages] == [("deu",), ("fas", "ara"), ("eng",)]


def test_an_unclear_orientation_tries_both(tesseract: Tesseract) -> None:
    tesseract.confidence = lambda _: 0.5
    _read(tesseract)
    assert [languages for languages, _ in tesseract.pages] == [("eng",), ("eng",), ("fas", "ara")]


def test_fixed_languages_are_kept(tesseract: Tesseract) -> None:
    tesseract.confidence = lambda _: 0.5
    tesseract.orientation = cli.Orientation(0, "Arabic")
    assert _read(tesseract, languages=["deu"], fixed=True).languages == ["deu"]
    tesseract.orientation = None
    _read(tesseract, languages=["deu"], fixed=True)
    assert {languages for languages, _ in tesseract.pages} == {("deu",)}


@pytest.mark.parametrize(("second", "expected"), [(0.8, 0.8), (0.4, 0.5)])
def test_faint_print_is_read_again_at_the_highest_resolution(
    tesseract: Tesseract, second: float, expected: float
) -> None:
    tesseract.orientation = cli.Orientation(0, "Latin")
    tesseract.confidence = lambda run: 0.5 if run == 1 else second
    result = _read(tesseract, max_dpi=300, scan_dpi=150)
    assert result.confidence == expected
    assert [dpi for _, dpi in tesseract.pages] == [200, 300]


@pytest.mark.parametrize(("second", "expected"), [(0.9, 0.9), (0.4, 0.5)])
def test_a_noisy_page_is_smoothed_and_read_again(
    tesseract: Tesseract, monkeypatch: pytest.MonkeyPatch, second: float, expected: float
) -> None:
    original, asked = recognizer.render_clean, []

    def noisy(*args: Any, **options: Any) -> Any:
        asked.append(options.get("smoother", False))
        image = original(*args, **options)
        image.noisy = True
        return image

    monkeypatch.setattr(recognizer, "render_clean", noisy)
    tesseract.orientation = cli.Orientation(0, "Latin")
    tesseract.confidence = lambda run: 0.5 if run == 1 else second
    assert _read(tesseract, max_dpi=300).confidence == expected
    assert asked == [False, True]


def test_the_language_of_the_text_is_used_and_remembered(tesseract: Tesseract) -> None:
    reader = PageRecognizer(["deu"], max_dpi=200)
    assert reader.read(tesseract.page).languages == ["eng"]
    assert reader.read(tesseract.page).languages == ["eng"]
    assert [languages for languages, _ in tesseract.pages] == [("deu",), ("eng",), ("eng",)]


def test_another_language_must_not_be_less_sure(tesseract: Tesseract) -> None:
    tesseract.confidence = lambda run: 0.9 if run == 1 else 0.7
    assert _read(tesseract, languages=["deu"]).languages == ["deu"]


def test_languages_without_data_are_passed_on(tesseract: Tesseract) -> None:
    assert _read(tesseract, languages=["spa"], fixed=True).languages == ["spa"]


def test_a_photo_is_given_up_once_for_all_pages(
    tesseract: Tesseract, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recognizer, "_REMEMBERED", 1)
    tesseract.confidence = lambda _: 0.2
    reader = PageRecognizer(["eng"], max_dpi=200)
    region = (30.0, 40.0, 350.0, 90.0)
    for _ in range(2):
        assert not reader.read(tesseract.page, region=region, picture=True).parts
    assert len(tesseract.runs) == 1
    reader.read(tesseract.page, region=(30.0, 40.0, 300.0, 90.0), picture=True)
    reader.read(tesseract.page, region=region, picture=True)
    assert len(tesseract.runs) == 3  # the first one was forgotten


def test_a_picture_that_fills_the_page_is_a_scan(tesseract: Tesseract) -> None:
    tesseract.confidence = lambda _: 0.4
    assert _read(tesseract, region=(0.0, 0.0, 400.0, 300.0), picture=True).parts
    assert _read(tesseract, picture=True).parts


def test_a_doubtful_word_is_replaced_by_a_surer_reading(tesseract: Tesseract) -> None:
    original = tesseract.words
    tesseract.words = lambda dpi, conf: [  # type: ignore[method-assign]
        Word(w.text, w.box, 0.4 if w.text == "The" else conf, w.line) for w in original(dpi, conf)
    ]
    margin = round(200 / 5)
    tesseract.second_look = lambda _: [
        Word("One", (margin, margin + 5, margin + 60, margin + 25), 0.9)
    ]
    result = _read(tesseract)
    assert [run[0] for run in tesseract.runs] == [AUTO, SINGLE_BLOCK]
    assert result.parts[0][0].text == ENGLISH[0].replace("The", "One")


def test_replacements_that_match_no_single_line_become_new_lines() -> None:
    a = Word("a", (0, 0, 10, 10), 0.3, (1,))
    b = Word("b", (12, 0, 20, 10), 0.3, (2,))
    sure = Word("sure", (50, 0, 80, 10), 0.9, (1,))
    joined = Word("ab", (0, 0, 20, 10), 0.9)
    words, lines = _replace([a, b, sure], [a, b], [[joined], [Word("x", (90, 90, 95, 99), 0.9)]])
    assert words == [sure] and [line.text for line in lines] == ["ab", "x"]


def test_specks_and_noise_are_left_out(tesseract: Tesseract) -> None:
    extra = [
        Word("*", (900, 500, 910, 510), 0.3, (90,)),
        Word("a", (900, 540, 910, 550), 0.4, (91,)),
        Word("--", (900, 580, 910, 590), 0.9, (92,)),
        Word("xq", (900, 620, 910, 630), 0.55, (93,)),
        Word("smudge", (900, 660, 910, 670), 0.3, (94,)),
        Word("7", (900, 700, 910, 710), 0.7, (95,)),
    ]
    original = tesseract.words
    tesseract.words = lambda dpi, conf: original(dpi, conf) + extra  # type: ignore[method-assign]
    text = _read(tesseract).text
    assert text.split("\n\n") == ["\n".join(ENGLISH), "7"]


# --- Tables and charts --------------------------------------------------------------------


ROWS = [["Region", "2024", ""], ["", "Plan", "Real"], ["North", "120", "118"], ["West", "9", "8"]]


def _table_page(*, ruled: bool) -> fitz.Page:
    page = _document()
    for r, row in enumerate(ROWS):
        for c, text in enumerate(row):
            page.insert_text((45 + c * 90, 135 + r * 20), text)
    if ruled:
        for r in range(5):
            page.draw_line((40, 120 + r * 20), (310, 120 + r * 20))
        for c in range(4):
            page.draw_line((40 + c * 90, 120), (40 + c * 90, 200))
    return page


def _in(area: tuple[float, float], words: list[Word]) -> list[Word]:
    return [w for w in words if area[0] < w.box[1] < area[1]]


def test_a_ruled_table_is_read_apart_and_flattened(tesseract: Tesseract) -> None:
    tesseract.page = _table_page(ruled=True)
    scale = 200 / 72
    left, top = round(40 * scale) - 4, round(120 * scale) - 4
    everything = tesseract.words
    tesseract.words = lambda dpi, conf: _in((0, 110 * scale), everything(dpi, conf))  # type: ignore[method-assign]
    tesseract.second_look = lambda _: [
        Word(w.text, (w.box[0] - left, w.box[1] - top, w.box[2] - left, w.box[3] - top), 0.9)
        for w in _in((110 * scale, 900), everything(200, 0.9))
    ]
    result = _read(tesseract)
    (table,) = result.tables
    assert table.rows == [["Region", "2024 Plan", "2024 Real"], *ROWS[2:]]
    assert len(table.row_boxes) == 3
    assert table.box == pytest.approx((0.1, 0.4, 0.775, 0.667), abs=0.01)
    assert result.parts[1][0].text == "| Region | 2024 Plan | 2024 Real |\n| --- | --- | --- |"
    assert result.parts[1][1].text == "| North | 120 | 118 |"
    assert result.parts[0][0].text == ENGLISH[0]


def test_a_page_with_only_a_table_needs_one_run(tesseract: Tesseract) -> None:
    page = fitz.open().new_page(width=400, height=300)
    for r in range(5):
        page.draw_line((40, 120 + r * 20), (310, 120 + r * 20))
    for c in range(4):
        page.draw_line((40 + c * 90, 120), (40 + c * 90, 200))
        page.insert_text((50 + min(c, 2) * 90, 134), "word")
    tesseract.page = page
    _read(tesseract, fixed=True)
    assert AUTO not in [run[0] for run in tesseract.runs]


@pytest.mark.parametrize("complete", [True, False])
def test_an_aligned_table_is_read_again_as_a_block(tesseract: Tesseract, complete: bool) -> None:
    page = _document()
    for r, row in enumerate([["Item", "Count"], ["Red", "12"], ["Blue", "7"], ["Grey", "31"]]):
        for c, text in enumerate(row):
            page.insert_text((45 + c * 120, 135 + r * 16), text)
    tesseract.page = page
    scale = 200 / 72

    def block(_: int) -> list[Word]:
        words = _in((110 * scale, 900), tesseract.words(200, 0.95))
        x, y = (min(int(w.box[i]) for w in words) - 4 for i in (0, 1))
        moved = [
            Word(w.text.replace("7", "17"), (w.box[0] - x, w.box[1] - y, w.box[2] - x,
                                             w.box[3] - y), 0.95) for w in words
        ]  # fmt: skip
        return moved if complete else moved[:4]

    tesseract.second_look = block
    (table,) = _read(tesseract).tables
    assert table.rows[2] == ["Blue", "17" if complete else "7"]


def test_a_chart_is_marked_with_its_printed_labels(tesseract: Tesseract) -> None:
    page = _document()
    for n, value in enumerate(("30", "20", "10")):
        page.insert_text((60, 150 + 35 * n), value)
    page.insert_text((120, 240), "North")
    tesseract.page = page
    result = _read(tesseract)
    chart = [block.text for block in result.parts[-1]]
    assert result.chart and chart[0] == "[Chart on page 1, printed text only]"
    assert set(chart[1:]) == {"30", "20", "10", "North"}


# --- Page reader and pictures -------------------------------------------------------------


def _scan(page: fitz.Page, *, dpi: int = 150) -> fitz.Document:
    document = fitz.open()
    target = document.new_page(width=page.rect.width, height=page.rect.height)
    target.insert_image(target.rect, pixmap=page.get_pixmap(dpi=dpi))
    return document


def test_run_ocr_with_the_word_level_engine(tesseract: Tesseract) -> None:
    document = _scan(tesseract.page)
    document.new_page()
    result = run_ocr(document.tobytes(), [1, 2, 9], recognizer="tesseract", dpi=300)
    first, blank, missing = result.pages
    assert first.text == "\n".join(ENGLISH) and first.confidence == first.tesseract_confidence
    assert "".join(b["text"] for b in first.blocks) == "".join(ENGLISH)
    assert blank.status == "completed" and blank.text == "" and blank.confidence is None
    assert missing.status == "failed" and "page 9" in str(missing.warning)
    assert result.status == "partial" and result.avg_tesseract_confidence == 0.95


def test_tables_are_json_ready(tesseract: Tesseract) -> None:
    table = recognizer.RecognizedTable((0, 0, 1, 1), [["a"]], [(0, 0, 1, 1)], 0.98765)
    assert page_reader._tables([table]) == [
        {"rows": [["a"]], "row_boxes": [[0, 0, 1, 1]], "bbox": [0, 0, 1, 1], "confidence": 0.988}
    ]


def _with_picture(*, strips: int = 1) -> fitz.Document:
    source = _document()
    document = fitz.open()
    page = document.new_page(width=400, height=600)
    page.insert_text((40, 40), "Native text of the page above the picture.")
    for n in range(strips):
        clip = fitz.Rect(0, n * 300 / strips, 400, (n + 1) * 300 / strips)
        page.insert_image(
            (clip.x0, clip.y0 + 200, clip.x1, clip.y1 + 200),
            pixmap=source.get_pixmap(dpi=150, clip=clip),
        )
    page.insert_image((10, 560, 30, 580), pixmap=source.get_pixmap(dpi=30))  # an icon
    page.insert_image((410, 500, 500, 590), pixmap=source.get_pixmap(dpi=30))  # outside
    return document


@pytest.mark.parametrize("strips", [1, 3])
def test_pictures_are_read_beside_a_text_layer(tesseract: Tesseract, strips: int) -> None:
    document = _with_picture(strips=strips)
    ((box, dpi),) = pictures.picture_areas(document[0])
    assert box == pytest.approx((0, 200, 400, 500), abs=1) and dpi == pytest.approx(150, abs=2)
    job = OcrJob(["eng"], 300, "tesseract", pictures=True)
    (found,) = page_reader.WordLevelReader(document, job)(1).pictures
    assert found["parts"][0][0]["text"] == ENGLISH[0] and not found["chart"]
    assert found["bbox"] == pytest.approx([0, 0.333, 1, 0.833], abs=0.01)


def test_unreadable_pictures_give_nothing(tesseract: Tesseract) -> None:
    document = _with_picture()
    tesseract.confidence = lambda _: 0.5
    read = pictures.read_pictures(document[0], PageRecognizer(["eng"], max_dpi=200))
    assert read == []
    assert pictures.scan_dpi(document[0]) is None


def test_a_searchable_scan_is_not_read_again(tesseract: Tesseract) -> None:
    document = _scan(tesseract.page)
    page = document[0]
    assert pictures.scan_dpi(page) == pytest.approx(150, abs=1)
    reader = PageRecognizer(["eng"], max_dpi=200)
    assert pictures.read_pictures(page, reader)
    for index, text in enumerate(ENGLISH * 2):
        page.insert_text((40, 60 + 16 * index), text, render_mode=3)
    runs = len(tesseract.runs)
    assert pictures.read_pictures(page, reader) == [] and len(tesseract.runs) == runs


def test_text_over_a_picture_is_hidden(tesseract: Tesseract, monkeypatch: Any) -> None:
    document = _with_picture()
    document[0].insert_text((40, 450), "Printed over")
    seen: list[Any] = []
    reader = PageRecognizer(["eng"], max_dpi=200)
    monkeypatch.setattr(reader, "read", lambda page, **o: seen.append(o) or Recognized())
    pictures.read_pictures(document[0], reader)
    assert len(seen[0]["hide"]) == 2 and seen[0]["picture"]


def test_choose_recognizer(monkeypatch: pytest.MonkeyPatch) -> None:
    assert choose_recognizer("pymupdf") == "pymupdf"
    monkeypatch.setattr(cli, "installed_languages", lambda: INSTALLED)
    assert choose_recognizer("auto") == ocr_service.TESSERACT
    monkeypatch.setattr(cli, "installed_languages", frozenset)
    assert choose_recognizer("auto") == ocr_service.PYMUPDF


def test_blank_image_arrays_have_no_ink() -> None:
    assert not recognizer.ink(np.full((9, 9), 255, dtype=np.uint8)).any()
