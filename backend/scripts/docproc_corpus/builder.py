"""Deterministic content of the synthetic corpus (1.5.0, R15-01).

Every file is generated from ``texts.py``; nothing third-party is included. PDF and DOCX
bytes may differ between builds (library timestamps and ids), so the committed manifest
pins the SHA-256 of the committed files and the golden outputs pin the content.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import fitz  # type: ignore[import-untyped]
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph

from scripts.docproc_corpus.texts import INJECTION_TEXT, PARAGRAPHS, PII_LINES

LETTER = (612.0, 792.0)
LANGUAGES = ("en", "de", "es", "fr")
OCR_LANGUAGE_CODES = {"en": "eng", "de": "deu", "es": "spa", "fr": "fra"}
FIXED_TIME = datetime(2026, 1, 1, 12, 0, 0)


@dataclass(frozen=True)
class CorpusEntry:
    """One corpus file: its name, type, and what it is meant to exercise."""

    name: str
    file_type: str
    tags: tuple[str, ...]
    language: str | None = None
    ocr_languages: str | None = None
    notes: str = ""
    extra: dict[str, Any] = field(default_factory=dict)


def _page_text(language: str, page: int, paragraphs: int = 3) -> str:
    bank = PARAGRAPHS[language]
    return "\n\n".join(bank[(page + i) % len(bank)] for i in range(paragraphs))


def _native_page(doc: fitz.Document, language: str, page: int, title: str) -> None:
    sheet = doc.new_page(width=LETTER[0], height=LETTER[1])
    sheet.insert_text((72, 72), f"{title} - page {page + 1}", fontsize=16, fontname="hebo")
    leftover = sheet.insert_textbox(
        fitz.Rect(72, 90, 540, 740), _page_text(language, page), fontsize=11, fontname="helv"
    )
    if leftover < 0:
        raise ValueError("page text overflows the page")


def text_pdf(language: str, pages: int, title: str) -> bytes:
    doc = fitz.open()
    for index in range(pages):
        _native_page(doc, language, index, title)
    return _save(doc)


def _save(doc: fitz.Document, **kwargs: Any) -> bytes:
    doc.set_metadata({})
    return bytes(doc.tobytes(deflate=True, garbage=3, **kwargs))


def _scan_pdf(language: str, pages: int, title: str) -> bytes:
    """Image-only PDF: each page is a grayscale raster of a native page (no text layer)."""
    source = fitz.open()
    for index in range(pages):
        _native_page(source, language, index, title)
    scanned = fitz.open()
    for page in source:
        pix = page.get_pixmap(dpi=200, colorspace=fitz.csGRAY, alpha=False)
        sheet = scanned.new_page(width=LETTER[0], height=LETTER[1])
        sheet.insert_image(sheet.rect, stream=pix.tobytes("png"))
    return _save(scanned)


def multicolumn_pdf() -> bytes:
    doc = fitz.open()
    for page in range(2):
        sheet = doc.new_page(width=LETTER[0], height=LETTER[1])
        sheet.insert_text((72, 60), f"Two column layout - page {page + 1}", fontsize=16)
        columns = (fitz.Rect(60, 90, 290, 740), fitz.Rect(320, 90, 550, 740))
        for column, rect in enumerate(columns):
            body = _page_text("en", page + column, paragraphs=4)
            if sheet.insert_textbox(rect, body, fontsize=10, fontname="helv") < 0:
                raise ValueError("column text overflows")
    return _save(doc)


_REGIONS = ("North", "South", "East", "West", "Hub", "Port")


def _table_cell(row: int, col: int, page: int) -> str:
    return _REGIONS[row - 1] if col == 0 else str(row * 37 + col * 11 + page * 5)


def table_pdf() -> bytes:
    """Two pages with ruled tables (header row plus body rows) and a caption each."""
    doc = fitz.open()
    for page in range(2):
        sheet = doc.new_page(width=LETTER[0], height=LETTER[1])
        sheet.insert_text((72, 72), f"Table {page + 1}: shipments by region", fontsize=14)
        rows, cols, x0, y0, cw, rh = 5 + page, 4, 72, 100, 110, 28
        header = ["Region", "Orders", "Late", "Refunds"]
        for r in range(rows):
            for c in range(cols):
                cell = fitz.Rect(x0 + c * cw, y0 + r * rh, x0 + (c + 1) * cw, y0 + (r + 1) * rh)
                sheet.draw_rect(cell, color=(0, 0, 0), width=0.8)
                text = header[c] if r == 0 else _table_cell(r, c, page)
                sheet.insert_text((cell.x0 + 6, cell.y0 + 18), text, fontsize=10)
        sheet.insert_textbox(
            fitz.Rect(72, y0 + rows * rh + 20, 540, 740),
            _page_text("en", page, 2),
            fontsize=11,
            fontname="helv",
        )
    return _save(doc)


def mixed_pdf() -> bytes:
    """Native text pages around one image-only page."""
    doc = fitz.open()
    _native_page(doc, "en", 0, "Mixed document")
    raster = fitz.open()
    _native_page(raster, "en", 1, "Mixed document")
    pix = raster[0].get_pixmap(dpi=200, colorspace=fitz.csGRAY, alpha=False)
    sheet = doc.new_page(width=LETTER[0], height=LETTER[1])
    sheet.insert_image(sheet.rect, stream=pix.tobytes("png"))
    _native_page(doc, "en", 2, "Mixed document")
    return _save(doc)


def _add_hyperlink(paragraph: Paragraph, url: str, label: str) -> None:
    rel_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), rel_id)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = label
    run.append(text)
    link.append(run)
    paragraph._p.append(link)


def docx_bytes(*, tables: bool, links: bool) -> bytes:
    doc = Document()
    doc.core_properties.created = FIXED_TIME
    doc.core_properties.modified = FIXED_TIME
    doc.core_properties.author = "Rudix corpus"
    doc.add_heading("Warehouse operations handbook", level=1)
    for text in PARAGRAPHS["en"][:2]:
        doc.add_paragraph(text)
    if tables:
        table = doc.add_table(rows=4, cols=3)
        for r in range(4):
            for c in range(3):
                table.cell(r, c).text = ["Item", "Count", "Zone"][c] if r == 0 else f"R{r}C{c}"
    if links:
        paragraph = doc.add_paragraph("Read the policy at ")
        _add_hyperlink(paragraph, "https://docs.invalid/policy", "the policy page")
        paragraph.add_run(" before the first shift.")
    doc.add_paragraph("Umlaute: größere Teams, Café, ñandú.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def txt_corpus() -> dict[str, bytes]:
    body = "\n\n".join(PARAGRAPHS["de"][:3])
    return {
        "txt_utf8.txt": "\n\n".join(PARAGRAPHS["en"]).encode("utf-8"),
        "txt_utf8_bom.txt": ("﻿" + body).encode("utf-8"),
        "txt_utf16.txt": body.encode("utf-16"),
        "txt_latin1.txt": body.encode("latin-1"),
        "txt_cp1252.txt": (body + "\nPreis: 12€, “zitiert”").encode("cp1252"),
        "txt_pii.txt": ("\n".join(PII_LINES) + "\n\n" + PARAGRAPHS["en"][0]).encode("utf-8"),
        "txt_controls.txt": (
            "Header\x00with null\x07bell\n\n\n\n   spaced    out   words\t\ttabs\r\n"
            "line two​ zero width\nlast   line\x0c\n"
        ).encode(),
        "txt_whitespace_only.txt": b"   \n\n\t  \n",
        "txt_injection.txt": INJECTION_TEXT.encode("utf-8"),
        "txt_long.txt": "\n\n".join(
            _page_text(lang, i, 4) for i in range(30) for lang in ("en",)
        ).encode("utf-8"),
    }


def _zip_bomb_docx() -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", b"0" * (40 * 1024 * 1024))
    return out.getvalue()


def hostile_files() -> dict[str, bytes]:
    valid = text_pdf("en", 2, "Hostile base")
    encrypted_doc = fitz.open(stream=valid, filetype="pdf")
    encrypted = bytes(
        encrypted_doc.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="corpus-user", owner_pw="corpus-owner"
        )
    )
    huge = fitz.open()
    huge.new_page(width=14400, height=14400).insert_text((100, 200), "Huge page")
    return {
        "hostile_truncated.pdf": valid[: len(valid) * 6 // 10],
        "hostile_garbage.pdf": bytes(range(256)) * 8,
        "hostile_empty.pdf": b"",
        "hostile_encrypted.pdf": encrypted,
        "hostile_page_bomb.pdf": _save(huge),
        "hostile_header_only.pdf": b"%PDF-1.7\n",
        "hostile_zip_bomb.docx": _zip_bomb_docx(),
        "hostile_not_a_zip.docx": b"PK\x03\x04 this is not a real archive" * 4,
        "hostile_empty.docx": b"",
        "hostile_empty.txt": b"",
    }


def build_files() -> dict[str, tuple[bytes, CorpusEntry]]:
    """Every corpus file with its manifest entry."""
    files: dict[str, tuple[bytes, CorpusEntry]] = {}

    def add(entry: CorpusEntry, data: bytes) -> None:
        files[entry.name] = (data, entry)

    for lang, pages in (("en", 3), ("de", 2), ("es", 2), ("fr", 2)):
        add(
            CorpusEntry(f"text_{lang}_{pages}p.pdf", "pdf", ("text_pdf",), language=lang),
            text_pdf(lang, pages, f"Report {lang}"),
        )
        scan_pages = 3 if lang == "en" else 1
        add(
            CorpusEntry(
                f"scan_{lang}_{scan_pages}p.pdf",
                "pdf",
                ("scanned_pdf", "ocr"),
                language=lang,
                ocr_languages=OCR_LANGUAGE_CODES[lang],
            ),
            _scan_pdf(lang, scan_pages, f"Report {lang}"),
        )
    add(CorpusEntry("layout_multicolumn_2p.pdf", "pdf", ("multi_column",), "en"), multicolumn_pdf())
    add(CorpusEntry("layout_tables_2p.pdf", "pdf", ("tables",), "en"), table_pdf())
    add(
        CorpusEntry("mixed_native_scan_3p.pdf", "pdf", ("mixed", "ocr"), "en", "eng"),
        mixed_pdf(),
    )
    add(
        CorpusEntry("large_text_200p.pdf", "pdf", ("large",), "en", notes="200 native pages"),
        text_pdf("en", 200, "Large report"),
    )
    add(
        CorpusEntry(
            "large_scan_12p.pdf",
            "pdf",
            ("large", "scanned_pdf", "ocr"),
            "en",
            "eng",
            notes="12 scanned pages for OCR throughput",
        ),
        _scan_pdf("en", 12, "Large scan"),
    )
    add(
        CorpusEntry("docx_tables_links.docx", "docx", ("tables", "links"), "en"),
        docx_bytes(tables=True, links=True),
    )
    add(
        CorpusEntry("docx_plain.docx", "docx", ("plain",), "en"),
        docx_bytes(tables=False, links=False),
    )
    for name, data in txt_corpus().items():
        tags = ("encoding",) if name.startswith(("txt_utf", "txt_latin", "txt_cp")) else ("text",)
        if name == "txt_pii.txt":
            tags = ("dlp",)
        if name == "txt_controls.txt":
            tags = ("normalization",)
        if name == "txt_injection.txt":
            tags = ("untrusted_content",)
        add(CorpusEntry(name, "txt", tags), data)
    for name, data in hostile_files().items():
        add(CorpusEntry(name, name.rsplit(".", 1)[1], ("hostile",)), data)
    return files


def write_corpus(directory: Path) -> list[CorpusEntry]:
    """Write every file into ``directory`` and return the entries."""
    directory.mkdir(parents=True, exist_ok=True)
    entries: list[CorpusEntry] = []
    for name, (data, entry) in sorted(build_files().items()):
        (directory / name).write_bytes(data)
        entries.append(entry)
    return entries
