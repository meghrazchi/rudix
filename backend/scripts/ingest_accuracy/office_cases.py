"""DOCX and TXT files the pipeline was improved on. New hidden ones belong in ``unseen``."""

from __future__ import annotations

from io import BytesIO
from typing import Any

from docx import Document
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls

from scripts.ingest_accuracy.checks import Case, at_most, cell, checks, order, section, text
from scripts.ingest_accuracy.pdf_cases import (
    GEAR,
    LIABILITY,
    REGIONS,
    RETURNS,
    STEPS,
    WARRANTY,
)
from scripts.ocr_benchmark import texts as t


def save(doc: Any) -> bytes:
    stream = BytesIO()
    doc.save(stream)
    return stream.getvalue()


def add_table(doc: Any, rows: list[list[str]]) -> Any:
    table = doc.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    return table


def insert(doc: Any, xml: str) -> None:
    """Raw WordprocessingML before the section properties of the body."""
    doc.element.body.insert(len(doc.element.body) - 1, parse_xml(xml))


def _run(value: str, tag: str = "t") -> str:
    return f'<w:r><w:{tag} xml:space="preserve">{value}</w:{tag}></w:r>'


def _headings() -> bytes:
    """Heading styles, also on titles a line rule would not take for a heading."""
    doc = Document()
    doc.add_heading("Service agreement", 0)
    doc.add_heading("What happens if a device is lost?", 1)
    doc.add_paragraph(LIABILITY)
    doc.add_heading("Returning goods: periods, costs and the form that must be enclosed", 1)
    doc.add_paragraph(RETURNS)
    doc.add_heading("exceptions", 2)
    doc.add_paragraph("Opened software is excluded.")
    doc.add_heading("Warranty", 1)
    doc.add_paragraph(WARRANTY)
    return save(doc)


GAPS = [
    ["Room", "Monday", "Tuesday", "Wednesday"],
    ["A101", "Physics", "", "Biology"],
    ["A102", "", "", "History"],
    ["A103", "Music", "Drama", ""],
]


def _table_gaps() -> bytes:
    doc = Document()
    doc.add_heading("Room plan", 1)
    add_table(doc, GAPS)
    return save(doc)


def _table_merged() -> bytes:
    """Merged cells, and a cell of two paragraphs."""
    doc = Document()
    doc.add_heading("Sales", 1)
    table = add_table(doc, REGIONS)
    for first, last in ((1, 3), (4, 5)):
        table.cell(first, 0).merge(table.cell(last, 0)).text = REGIONS[first][0]
    table.cell(1, 1).text = "Hamburg\nHarbour office"
    doc.add_heading("Plan", 1)
    plan = add_table(doc, [["Item", "2024", "", "2025"], ["", "Plan", "Actual", "Plan"],
                           ["Rent", "12", "13", "14"], ["Energy", "7", "9", "8"]])  # fmt: skip
    plan.cell(0, 1).merge(plan.cell(0, 2)).text = "2024"
    return save(doc)


def _lists() -> bytes:
    """Numbers and bullets come from the list style, not from the text."""
    doc = Document()
    doc.add_heading("Replacing the fuse", 1)
    doc.add_paragraph("Work in this order:")
    for step in STEPS:
        doc.add_paragraph(step, style="List Number")
    doc.add_heading("Required equipment", 1)
    for name in GEAR:
        doc.add_paragraph(name, style="List Bullet")
    return save(doc)


def _hidden_places() -> bytes:
    """Text in content controls, accepted insertions, text boxes, and notes."""
    doc = Document()
    doc.add_heading("Order", 1)
    names = nsdecls("w")
    insert(doc, f"<w:sdt {names}><w:sdtContent><w:p>{_run('Order number 88-1207')}</w:p>"
                "</w:sdtContent></w:sdt>")  # fmt: skip
    mark = 'w:id="1" w:author="a" w:date="2025-01-01T00:00:00Z"'
    insert(doc, f"<w:p {names}>{_run('Delivery within ')}<w:del {mark}>{_run('10', 'delText')}"
                f"</w:del><w:ins {mark}>{_run('14')}</w:ins>{_run(' days.')}</w:p>")  # fmt: skip
    insert(doc, f"<w:p {names}>{_run('Payment by ')}<w:sdt><w:sdtContent>{_run('bank transfer')}"
                f"</w:sdtContent></w:sdt>{_run(' only.')}</w:p>")  # fmt: skip
    box = (
        f'<w:p {names} xmlns:v="urn:schemas-microsoft-com:vml"><w:r><w:pict><v:shape><v:textbox>'
        f"<w:txbxContent><w:p>{_run('Keep dry and below 25 degrees.')}</w:p></w:txbxContent>"
        "</v:textbox></v:shape></w:pict></w:r></w:p>"
    )
    insert(doc, box)
    doc.add_paragraph(WARRANTY)
    return save(doc)


def _plain(content: str, encoding: str) -> bytes:
    return content.encode(encoding)


def _long_text() -> bytes:
    parts = []
    for number in range(1, 9):
        parts += [f"{number}. Topic {number * 111}", "", RETURNS, "", LIABILITY, ""]
    return "\n".join(parts).encode()


def office_cases() -> list[Case]:
    german, persian, arabic = "\n\n".join(t.DE), "\n\n".join(t.FA), "\n\n".join(t.AR)
    return [
        Case("docx_headings", "docx", _headings, checks(
            section("What happens if a device is lost?", "Indirect losses"),
            section("Returning goods: periods, costs and the form that must be enclosed",
                    "within 30 days"),
            section("exceptions", "Opened software"), section("Warranty", "24 months"),
        )),
        Case("docx_table_gaps", "docx", _table_gaps, checks(
            cell("A101", "Wednesday", "Biology"), cell("A102", "Wednesday", "History"),
            cell("A103", "Tuesday", "Drama"), cell("A102", "Monday", ""),
            cell("A101", "Monday", "Physics"),
        )),
        Case("docx_table_merged", "docx", _table_merged, checks(
            cell("Bremen", "Region", "North"), cell("Bremen", "Sales", "275"),
            cell("Augsburg", "Region", "South"), cell("Hamburg Harbour office", "Sales", "410"),
            cell("Rent", "2024 Actual", "13"), cell("Energy", "2024 Plan", "7"),
            cell("Energy", "2025 Plan", "8"),
        )),
        Case("docx_lists", "docx", _lists, checks(
            text(*(f"{n}. {step}" for n, step in enumerate(STEPS, start=1))),
            text(*(f"\u2022 {name}" for name in GEAR)),
            section("Required equipment", *GEAR),
        )),
        Case("docx_hidden_places", "docx", _hidden_places, checks(
            text("Order number 88-1207", "Delivery within 14 days.", "Payment by bank transfer only.",
                 "Keep dry and below 25 degrees.", WARRANTY), at_most(0, "1014"),
            order("88-1207", "14 days", "bank transfer", "Keep dry"),
        )),
        Case("txt_utf16", "txt", lambda: _plain(german, "utf-16"), checks(text(*t.DE)), "de"),
        Case("txt_windows_1252", "txt", lambda: _plain(german, "cp1252"), checks(text(*t.DE)), "de"),
        Case("txt_windows_1256", "txt", lambda: _plain(arabic, "cp1256"), checks(text(*t.AR)), "ar"),
        Case("txt_persian", "txt", lambda: _plain(persian, "utf-8-sig"), checks(text(*t.FA)), "fa"),
        Case("txt_long", "txt", _long_text, checks(
            *(section(f"{n}. Topic {n * 111}", RETURNS) for n in (1, 8)), text(LIABILITY),
        )),
    ]  # fmt: skip
