"""Reference extractor (R14-05): mentions, normalization and hyperlinks, no database."""

from __future__ import annotations

import re
from io import BytesIO
from pathlib import Path
from uuid import uuid4

import fitz
import pytest
from docx import Document as DocxDocument

from app.domains.documents.extraction.reference_extractor import (
    Mention,
    extract_document_links,
    find_mentions,
    mention_hash,
    normalize_identifier,
    normalize_title,
    normalize_url,
)

PATTERNS = [re.compile(r"\b[A-Z]{2,6}-\d{2,6}\b")]


def _kinds(text: str, **kwargs: object) -> list[tuple[str, str]]:
    return [(m.kind, m.value) for m in find_mentions(text, PATTERNS, **kwargs)]  # type: ignore[arg-type]


def test_urls_trim_trailing_punctuation_and_repeat_once() -> None:
    text = "Open https://wiki.example.com/p/1. Also (https://wiki.example.com/p/1) again."
    assert _kinds(text) == [("url", "https://wiki.example.com/p/1")]


def test_quoted_and_capitalized_titles_after_a_cue() -> None:
    text = 'See "Data Retention Policy". Refer to Security Standard v2 for details.'
    found = find_mentions(text, [])
    assert [m.value for m in found] == [
        "Data Retention Policy",
        "Security Standard v2 for details",
    ]
    # Longest phrase first, trailing words dropped one by one. A single word out of a longer
    # phrase is only a title when a function word follows it.
    assert list(found[1].phrases()) == [
        "Security Standard v2 for details",
        "Security Standard v2 for",
        "Security Standard v2",
        "Security Standard",
    ]
    assert "Handbook" in list(Mention("name", "Handbook for the rules").phrases())


def test_a_single_generic_word_prefix_is_not_tried() -> None:
    found = find_mentions("see Section 4.2 of the Employee Handbook", [])
    assert "Section" not in list(found[0].phrases())
    assert list(Mention("name", "Handbook").phrases()) == ["Handbook"]


def test_lowercase_after_a_cue_is_not_a_title() -> None:
    assert find_mentions("see below for details, per the rules", []) == []


def test_file_names_and_identifiers() -> None:
    found = _kinds("The file handbook.PDF and POL-0012 plus pol-12 and AB-1.")
    assert ("file", "The file handbook.PDF") in found
    assert ("identifier", "POL-0012") in found
    assert not any(value == "AB-1" for _, value in found)


def test_position_is_carried_and_limit_caps_every_kind() -> None:
    chunk = uuid4()
    first = find_mentions("https://a.example.com/x", [], page_number=3, chunk_id=chunk)[0]
    assert (first.page_number, first.chunk_id) == (3, chunk)
    assert len(find_mentions("https://a.example.com/1 https://a.example.com/2", [], limit=1)) == 1
    assert len(_kinds('see "Alpha Doc" see "Beta Doc"', limit=1)) == 1
    assert len(_kinds("a.pdf b.pdf", limit=1)) == 1
    assert len(_kinds("POL-11 POL-22", limit=1)) == 1


def test_phrases_of_a_non_name_mention_is_the_value() -> None:
    assert list(Mention("url", "https://x.example.com").phrases()) == ["https://x.example.com"]
    assert list(Mention("name", "").phrases()) == [""]
    assert list(Mention("name", "ab").phrases()) == []


def test_normalize_url_keeps_only_identifier_query_keys() -> None:
    url = "HTTPS://user:pw@Wiki.Example.com:8443/a/b/?pageId=5&token=secret&x=1#frag"
    assert normalize_url(url) == "https://wiki.example.com:8443/a/b?pageid=5"
    assert normalize_url("https://wiki.example.com/") == "https://wiki.example.com"
    assert normalize_url("ftp://wiki.example.com/a") is None
    assert normalize_url("https:///nohost") is None
    assert normalize_url("http://[bad") is None


def test_normalizers_ignore_case_punctuation_and_spacing() -> None:
    assert normalize_title("Security_Policy -  v2.0") == normalize_title("security policy v2 0")
    assert normalize_identifier("pol-12") == normalize_identifier("POL 12") == "POL12"
    assert mention_hash("name", "a") != mention_hash("url", "a")
    assert len(mention_hash("name", "a")) == 64


def _pdf_with_links(path: Path) -> None:
    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), "hello")
    page.insert_link(
        {
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(72, 60, 120, 80),
            "uri": "https://wiki.example.com/page?pageId=9&token=s#x",
        }
    )
    page.insert_link(
        {"kind": fitz.LINK_URI, "from": fitz.Rect(72, 90, 120, 100), "uri": "mailto:a@b.c"}
    )
    page.insert_link({"kind": fitz.LINK_GOTO, "from": fitz.Rect(72, 110, 120, 120), "page": 0})
    page.insert_link(
        {
            "kind": fitz.LINK_URI,
            "from": fitz.Rect(72, 130, 120, 140),
            "uri": "https://wiki.example.com/page?pageId=9",
        }
    )
    document.save(str(path))
    document.close()


def test_pdf_links_are_normalized_distinct_and_have_pages(tmp_path: Path) -> None:
    path = tmp_path / "a.pdf"
    _pdf_with_links(path)
    links = extract_document_links(path, "PDF")
    assert links == [{"url": "https://wiki.example.com/page?pageid=9", "page_number": 1}]
    assert extract_document_links(path.read_bytes(), "pdf") == links


def test_pdf_links_stop_at_the_limit(tmp_path: Path) -> None:
    document = fitz.open()
    page = document.new_page()
    for index in range(6):
        page.insert_link(
            {
                "kind": fitz.LINK_URI,
                "from": fitz.Rect(10, 10 + index * 20, 50, 20 + index * 20),
                "uri": f"https://e.example.com/{index}",
            }
        )
    path = tmp_path / "many.pdf"
    document.save(str(path))
    document.close()
    assert len(extract_document_links(path, "pdf", limit=2)) == 2
    assert len(extract_document_links(path, "pdf", limit=1)) == 1


def _docx_bytes(
    urls: tuple[str, ...] = ("https://wiki.example.com/d/1", "mailto:a@b.c"),
) -> bytes:
    document = DocxDocument()
    paragraph = document.add_paragraph("see ")
    for url in urls:
        rid = document.part.relate_to(
            url,
            "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
            is_external=True,
        )
        assert rid
    paragraph.add_run("x")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_docx_links_from_bytes_and_path(tmp_path: Path) -> None:
    content = _docx_bytes()
    expected = [{"url": "https://wiki.example.com/d/1", "page_number": None}]
    assert extract_document_links(content, "docx") == expected
    path = tmp_path / "a.docx"
    path.write_bytes(content)
    assert extract_document_links(path, "docx") == expected
    many = _docx_bytes(tuple(f"https://wiki.example.com/d/{n}" for n in range(9)))
    assert len(extract_document_links(many, "docx", limit=1)) == 1


def test_other_types_have_no_links_and_bad_files_raise() -> None:
    assert extract_document_links(b"text", "txt") == []
    with pytest.raises(RuntimeError):
        extract_document_links(b"not a pdf", "pdf")
