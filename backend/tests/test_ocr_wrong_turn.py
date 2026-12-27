"""A page with many alike lines is not mistaken for a sideways page."""

from __future__ import annotations

import shutil
from typing import Any

import fitz  # type: ignore[import-untyped]
import pytest

from app.domains.documents.ocr import recognizer
from app.domains.documents.ocr import tesseract_cli as cli
from app.domains.documents.ocr.recognizer import PageRecognizer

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
