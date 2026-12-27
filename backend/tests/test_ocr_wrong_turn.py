"""A page with many alike lines is not mistaken for a sideways page."""

from __future__ import annotations

import shutil
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from app.domains.documents.ocr import recognizer
from app.domains.documents.ocr import tesseract_cli as cli
from app.domains.documents.ocr.recognizer import PageRecognizer
from app.domains.documents.ocr.tesseract_cli import Word

LINES = [f"Item {n} of the report is kept by the office for {n + 2} years." for n in range(20)]


@pytest.mark.parametrize(
    ("guess", "right", "expected"),
    [(90.0, 0.0, [90.0, 0.0]), (0.0, 90.0, [0.0, 90.0]), (90.0, 90.0, [90.0])],
)
def test_words_standing_on_end_undo_a_wrong_turn(
    monkeypatch: pytest.MonkeyPatch, guess: float, right: float, expected: list[float]
) -> None:
    page = fitz.open().new_page(width=400, height=600)
    for index, text in enumerate(LINES):
        page.insert_text((40, 60 + 24 * index), text)
    rotations: list[float] = []
    prepare = PageRecognizer._prepare

    def prepared(self: PageRecognizer, page: Any, dpi: float, rotation: float, *rest: Any) -> Any:
        rotations.append(rotation)
        return prepare(self, page, dpi, rotation, *rest)

    def recognize(*_: Any, **__: Any) -> list[cli.Word]:
        lying = rotations[-1] == right
        box = (100.0, 100.0, 200.0, 120.0) if lying else (100.0, 100.0, 120.0, 200.0)
        return [cli.Word("report", box, 0.95, (1, 1))]

    monkeypatch.setattr(PageRecognizer, "_prepare", prepared)
    monkeypatch.setattr(recognizer, "find_rotation", lambda *_, **__: guess)
    monkeypatch.setattr(cli, "recognize", recognize)
    monkeypatch.setattr(cli, "detect_orientation", lambda *_, **__: None)
    monkeypatch.setattr(cli, "installed_languages", lambda: frozenset({"eng"}))
    PageRecognizer(["eng"], max_dpi=200).read(page)
    assert rotations == expected


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs the Tesseract program")
@pytest.mark.parametrize("turn", [0, 90, 180, 270])
def test_a_list_is_read_from_top_to_bottom_however_it_was_scanned(turn: int) -> None:
    source = fitz.open().new_page(width=400, height=600)
    for index, text in enumerate(LINES):
        source.insert_text((40, 60 + 24 * index), text)
    size = (400, 600) if turn % 180 == 0 else (600, 400)
    page = fitz.open().new_page(width=size[0], height=size[1])
    page.insert_image(page.rect, pixmap=source.get_pixmap(dpi=200), rotate=turn)
    result = PageRecognizer(["eng"], max_dpi=200).read(page)
    assert [line[:7] for line in result.text.splitlines() if line] == [line[:7] for line in LINES]


def test_two_second_looks_at_one_doubtful_word_do_not_fail_the_page() -> None:
    from app.domains.documents.ocr.recognizer import _replace

    old = Word("l0", (0, 0, 40, 10), 0.3, (1, 0))
    after = Word("years", (50, 0, 90, 10), 0.9, (1, 0))
    left = Word("1", (0, 0, 18, 10), 0.9, (9, 0))
    right = Word("0", (20, 0, 40, 10), 0.9, (9, 1))
    words, lines = _replace([old, after], [old], [[left], [right]])
    assert [word.text for word in words] == ["1", "years"]
    assert [line.text for line in lines] == ["0"]


def test_a_column_of_numbers_is_not_an_axis_title() -> None:
    from app.domains.documents.ocr.layout import printed_upwards

    def stack(texts: list[str]) -> list[Word]:
        return [Word(t, (0, 12 * i, 10, 12 * i + 10), 0.9, (i, 0)) for i, t in enumerate(texts)]

    assert printed_upwards(stack(["10", "11", "12", "13", "14"])) == []
    assert len(printed_upwards(stack(list("Sales")))) == 5
    # "of" at the same place of five alike lines
    short = stack(["of"] * 5)
    beside = [Word("report", (14, w.box[1], 50, w.box[3]), 0.9, w.line) for w in short]
    assert printed_upwards([*short, *beside]) == []


def test_the_warning_of_a_failed_page_holds_no_text_of_the_page(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import fitz  # type: ignore[import-untyped]

    from app.domains.documents.ocr import recognizer
    from app.domains.documents.ocr.page_reader import WordLevelReader
    from app.domains.documents.services.ocr_service import OcrJob

    def fail(*_: object, **__: object) -> None:
        raise ValueError("salary of a person")

    monkeypatch.setattr(recognizer.PageRecognizer, "read", fail)
    document = fitz.open()
    document.new_page().insert_text((40, 60), "text")
    page = WordLevelReader(document, OcrJob(["eng"], 200, "tesseract"))(1)
    assert (page.status, page.warning) == ("failed", "OCR failed on page 1: ValueError")
