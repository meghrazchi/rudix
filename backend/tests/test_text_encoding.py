"""TXT files that are not UTF-8."""

from __future__ import annotations

import pytest

from app.domains.documents.extraction.text_encoding import detect_encoding
from app.domains.documents.services.text_extraction import iter_txt_sections

GERMAN = "Die Prüfung der Anlage ist jährlich fällig. Größe und Maße stehen im Anhang."
ARABIC = "يجب على الفريق فحص المضخة مرتين في السنة وتسجيل النتائج في التقرير"


@pytest.mark.parametrize(
    "encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-32", "utf-16-le", "utf-16-be", "cp1252"]
)
def test_german_text_survives(encoding: str) -> None:
    assert [s.text for s in iter_txt_sections(GERMAN.encode(encoding))] == [GERMAN]


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "cp1256"])
def test_arabic_text_survives(encoding: str) -> None:
    assert [s.text for s in iter_txt_sections(ARABIC.encode(encoding))] == [ARABIC]


@pytest.mark.parametrize("mark", [b"\xff\xfe", b"\xfe\xff"])
def test_a_byte_order_mark_names_the_encoding(mark: bytes) -> None:
    assert detect_encoding(mark + b"\x00a") == "utf-16"


def test_other_files_are_read_as_utf8() -> None:
    assert detect_encoding(b"") == "utf-8"
    assert detect_encoding(b"a") == "utf-8"
    assert detect_encoding(b"plain ascii") == "utf-8"
    # A few damaged places in good UTF-8, also a character cut at the end of the sample.
    assert detect_encoding(GERMAN.encode() + b" \xff") == "utf-8"
    assert detect_encoding("ä".encode() * 4 + b"\xc3") == "utf-8"
    # Mostly high bytes that are not Arabic, and single ones that are not Western.
    assert detect_encoding("Проверка насоса".encode("koi8-r")) == "utf-8"
    assert detect_encoding(b"abc \x81 def \x8d ghi") == "utf-8"
