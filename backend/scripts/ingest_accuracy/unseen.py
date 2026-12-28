"""Layouts written before the pipeline was changed and first scored after the changes.

Do not tune rules on these. When a case here led to a repair, move it to the other sets and
write a new one, or its score no longer says how well the rules carry over.
"""

from __future__ import annotations

import fitz  # type: ignore[import-untyped]
from docx import Document
from docx.oxml.ns import nsdecls, qn

from scripts.ingest_accuracy import draw
from scripts.ingest_accuracy.checks import (
    Case,
    at_most,
    cell,
    checks,
    on_page,
    order,
    section,
    text,
)
from scripts.ingest_accuracy.office_cases import _run, add_table, insert, save
from scripts.ocr_benchmark import texts as t
from scripts.ocr_benchmark.corpus import _box, _html, scan

STORAGE = (
    "Reels are stored upright in a dry room between 5 and 30 degrees. Reels that stood in the "
    "rain must dry for 48 hours before they are unwound."
)
TRANSPORT = (
    "Forklifts lift a reel at both flanges at the same time. Ropes around the outer layer leave "
    "dents that shorten the life of the insulation."
)
TESTING = (
    "Every reel is tested with 3.5 kilovolts for five minutes. The record is kept for ten years "
    "and handed to the buyer on request."
)
CABLES = [["Type", "Diameter", "Weight"], ["NYM-J 3x1.5", "8.8 mm", "120 kg"],
          ["NYM-J 5x2.5", "11.6 mm", "245 kg"], ["NYY-J 4x16", "21.9 mm", "1100 kg"]]  # fmt: skip


def _column_table() -> bytes:
    """A table inside the left column, with text above and below it."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 70, "Storage", x=50)
    y = draw.paragraph(page, y, STORAGE, x=50, right=280)
    y = draw.heading(page, y + 5, "Cable types", x=50)
    y = draw.table(page, y, CABLES, [50, 130, 205, 280])
    y = draw.heading(page, y + 5, "Transport", x=50)
    draw.paragraph(page, y, TRANSPORT, x=50, right=280)
    y = draw.heading(page, 70, "Testing", x=315)
    draw.paragraph(page, y, f"{TESTING} {STORAGE}", x=315, right=545)
    return draw.finish(doc)


SHIFTS = [["Hall", "Shift", "Lead", "Machines"], ["Hall 1", "Early", "Okafor", "14"],
          ["", "Late", "Lindqvist", "11"], ["Hall 2", "Early", "Moreau", "9"],
          ["", "Late", "Petrov", "7"], ["", "Night", "Sato", "3"]]  # fmt: skip


def _two_tables() -> bytes:
    """Two tables with their own headings and a sentence between them; one with merged cells."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 90, "Shift leads")
    y = draw.table(page, y, SHIFTS, [70, 150, 230, 330, 420], skip=((2, 0), (4, 0), (5, 0)))
    y = draw.paragraph(page, y, "Changes are announced one week ahead.")
    y = draw.heading(page, y, "Cable weights")
    y = draw.table(page, y, CABLES, [70, 190, 290, 400], height=26)
    draw.paragraph(page, y, "Weights include the wooden reel.")
    return draw.finish(doc)


LOG = [[f"{n:02d}.03.", name, note] for n, (name, note) in enumerate(
    [("Pump A", "oil changed"), ("Pump B", "seal replaced"), ("Fan 3", "belt tightened"),
     ("Gate 7", "sensor cleaned"), ("Lift 2", "brake checked")] * 11, start=1)]  # fmt: skip
LOG_HEADER = ["Date", "Machine", "Work done"]


def _repeated_header_table() -> bytes:
    """Three pages without numbers in the cells; the producer repeated the header itself."""
    doc = fitz.open()
    for part in range(3):
        page = draw.new_page(doc)
        page.insert_text((70, 40), "Maintenance log", fontsize=9)
        rows = [LOG_HEADER, *LOG[part * 20 : part * 20 + 20]]
        draw.table(page, 70, rows, [70, 150, 280, 460], height=30)
        page.insert_text((480, 815), f"{part + 1}/3", fontsize=9)
    return draw.finish(doc)


NESTED = [("a)", "Protokoll der Sitzung", 24), ("b)", "Liste der Mitglieder", 24),
          ("\u2013", "mit Anschrift und Telefonnummer", 48), ("c)", "Bericht der Kasse", 24)]  # fmt: skip


def _german_nested_list() -> bytes:
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "\u00a7 7 Unterlagen")
    y = draw.paragraph(page, y, "Der Vorstand legt folgende Unterlagen vor:")
    for mark, name, indent in NESTED:
        y = draw.item(page, y, mark, name, x=70 + indent)
    y = draw.heading(page, y + 14, "\u00a7 8 Fristen")
    draw.paragraph(page, y, "Die Unterlagen sind 14 Tage vor der Versammlung zu versenden.")
    return draw.finish(doc)


PAIRS = [("Serial no.", "XR-7741", "Built", "2019"), ("Owner", "Port of Delft", "Weight", "740 kg"),
         ("Inspector", "Ilse Brandt", "Valid until", "June 2027")]  # fmt: skip


def _double_form() -> bytes:
    """Two label and value pairs per line."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Inspection sheet")
    for index, row in enumerate(PAIRS):
        for x, value in zip((70, 150, 310, 390), row, strict=True):
            page.insert_text((x, y + index * 24), value, fontsize=10)
    draw.paragraph(page, y + 100, TESTING)
    return draw.finish(doc)


def _landscape() -> bytes:
    """A page turned by 90 degrees in the viewer, with a table between two paragraphs."""
    source = fitz.open()
    page = source.new_page(width=842, height=595)
    y = draw.heading(page, 70, "Cable data")
    y = draw.paragraph(page, y, STORAGE, right=760)
    y = draw.table(page, y, CABLES, [70, 270, 470, 670])
    draw.heading(page, y, "Transport")
    draw.paragraph(page, y + 24, TRANSPORT, right=760)
    doc = fitz.open()
    turned = doc.new_page(width=595, height=842)
    turned.show_pdf_page(turned.rect, source, 0, rotate=90)
    turned.set_rotation(90)
    return draw.finish(doc)


def _raised(page: fitz.Page, y: float, parts: list[tuple[str, bool]]) -> None:
    x = 70.0
    for part, up in parts:
        size = 6.5 if up else 10.5
        page.insert_text((x, y - (4 if up else 0)), part, fontsize=size)
        x += fitz.get_text_length(part, "helv", size)


def _units_and_notes() -> bytes:
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Floor space")
    _raised(page, y, [("The hall has 940 m", False), ("2", True), (" and cost 3,200", False),
                      ("4", True), (" euros per month.", False)])  # fmt: skip
    _raised(page, y + 30, [("It was built in 1987", False), ("5", True), (" by the city.", False)])
    draw.paragraph(page, 740, "4 Without heating. 5 Rebuilt after the flood.", size=8)
    return draw.finish(doc)


def _arabic_pages() -> bytes:
    doc = fitz.open()
    for number, (title, body) in enumerate(zip(("الصيانة", "الضغط", "الخلاصة"),
                                               (t.AR[0], t.AR[1], t.AR[0]), strict=True), start=1):  # fmt: skip
        page = draw.new_page(doc)
        _box(page, (70, 25, 525, 45), _html(["التقرير السنوي"], rtl=True))
        _box(page, (70, 80, 525, 110), f'<p dir="rtl"><b>{title}</b></p>')
        _box(page, (70, 120, 525, 400), _html([body], rtl=True))
        page.insert_text((295, 815), str(number), fontsize=9)
    return draw.finish(doc)


PERSIAN = [
    ["شهر", "فروش", "کارمند"],
    ["تهران", "320", "14"],
    ["یزد", "95", "4"],
    ["رشت", "110", "6"],
]


def _persian_table() -> bytes:
    """A ruled table with right-to-left cells between two sections."""
    doc = fitz.open()
    page = draw.new_page(doc)
    _box(page, (70, 70, 525, 95), '<p dir="rtl"><b>فروش شهرها</b></p>')
    edges = [150, 275, 400, 525]
    for r in range(5):
        page.draw_line((150, 110 + r * 28), (525, 110 + r * 28))
    for x in edges:
        page.draw_line((x, 110), (x, 222))
    for r, row in enumerate(PERSIAN):
        for c, value in enumerate(row):
            _box(page, (edges[2 - c] + 5, 114 + r * 28, edges[3 - c] - 5, 136 + r * 28),
                 _html([value], rtl=True))  # fmt: skip
    _box(page, (70, 250, 525, 275), '<p dir="rtl"><b>نگهداری</b></p>')
    _box(page, (70, 285, 525, 400), _html([t.FA[0]], rtl=True))
    return draw.finish(doc)


def _scanned_sections() -> bytes:
    source = fitz.open()
    page = draw.new_page(source)
    y = draw.heading(page, 80, "Storage")
    y = draw.paragraph(page, y, STORAGE)
    y = draw.heading(page, y + 8, "Cable weights")
    y = draw.table(page, y, CABLES, [70, 190, 290, 400])
    y = draw.heading(page, y + 8, "Transport")
    draw.paragraph(page, y, TRANSPORT)
    return draw.finish(scan(source))


def _callout() -> bytes:
    """A shaded note, drawn first, between two sections."""
    doc = fitz.open()
    page = draw.new_page(doc)
    page.draw_rect((65, 205, 530, 262), fill=(0.93, 0.93, 0.85), color=(0.5, 0.5, 0.4))
    draw.paragraph(
        page, 222, "Caution: never unwind a reel below minus 5 degrees, the sheath breaks."
    )
    y = draw.heading(page, 80, "Storage")
    draw.paragraph(page, y, STORAGE)
    y = draw.heading(page, 300, "Transport")
    draw.paragraph(page, y, TRANSPORT)
    return draw.finish(doc)


def _choice_fields() -> bytes:
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Application for parental leave")
    y = draw.paragraph(page, y, "Please hand in the form seven weeks before the leave starts.")
    kinds = fitz.PDF_WIDGET_TYPE_COMBOBOX, fitz.PDF_WIDGET_TYPE_TEXT, fitz.PDF_WIDGET_TYPE_CHECKBOX
    for kind, label, value in zip(kinds, ("Department", "First day", "Part time"),
                                  ("Accounting", "3 August 2026", "Yes"), strict=True):  # fmt: skip
        page.insert_text((70, y), label, fontsize=10.5)
        field = fitz.Widget()
        field.field_type, field.field_name = kind, label
        if kind == fitz.PDF_WIDGET_TYPE_COMBOBOX:
            field.choice_values = ["Accounting", "Sales"]
        field.field_value = True if kind == fitz.PDF_WIDGET_TYPE_CHECKBOX else value
        field.rect = fitz.Rect(200, y - 12, 215 if value == "Yes" else 400, y + 4)
        page.add_widget(field)
        y += 28
    return draw.finish(doc)


def _shared_images() -> bytes:
    """Every page lists all pictures of the file, but shows only one small logo."""
    doc = fitz.open()
    first = draw.new_page(doc)
    for index in range(12):
        pixels = fitz.Pixmap(fitz.csGRAY, 40, 40, bytes([index * 20]) * 1600, False)
        first.insert_image((30 + index * 20, 600, 45 + index * 20, 615), pixmap=pixels)
    names = first.get_images()
    draw.paragraph(first, 80, STORAGE)
    for body in (TRANSPORT, TESTING):
        page = draw.new_page(doc)
        draw.paragraph(page, 80, body)
        resources = "".join(f"/{image[7]} {image[0]} 0 R " for image in names)
        kind, target = doc.xref_get_key(page.xref, "Resources")
        holder = int(target.split()[0]) if kind == "xref" else page.xref
        key = "XObject" if kind == "xref" else "Resources/XObject"
        doc.xref_set_key(holder, key, f"<<{resources}>>")
    return draw.finish(doc)


def _docx_outline() -> bytes:
    """Numbered headings and clauses whose numbers only exist in the numbering part."""
    doc = Document()
    style = doc.styles.add_style("Clause title", 1)
    style.base_style = doc.styles["Heading 2"]
    numbering = doc.part.numbering_part.element
    levels = "".join(
        f'<w:lvl w:ilvl="{n}"><w:start w:val="1"/><w:numFmt w:val="{form}"/>'
        f'<w:lvlText w:val="{pattern}"/></w:lvl>'
        for n, (form, pattern) in enumerate(
            (("decimal", "%1."), ("decimal", "%1.%2"), ("lowerLetter", "%3)"))
        )
    )
    from docx.oxml import parse_xml

    numbering.insert(0, parse_xml(
        f'<w:abstractNum {nsdecls("w")} w:abstractNumId="77">{levels}</w:abstractNum>'))  # fmt: skip
    numbering.append(parse_xml(
        f'<w:num {nsdecls("w")} w:numId="77"><w:abstractNumId w:val="77"/></w:num>'))  # fmt: skip

    def numbered(paragraph: object, level: int) -> None:
        properties = paragraph._p.get_or_add_pPr().get_or_add_numPr()  # type: ignore[attr-defined]
        properties.get_or_add_numId().val = 77
        properties.get_or_add_ilvl().val = level

    for title, clauses in (("Storage", (STORAGE,)), ("Transport", (TRANSPORT, TESTING))):
        numbered(doc.add_heading(title, 1), 0)
        for clause in clauses:
            numbered(doc.add_paragraph(clause), 1)
    numbered(doc.add_paragraph("Records in English"), 2)
    numbered(doc.add_paragraph("Records in Dutch"), 2)
    doc.add_paragraph("Special reels", style="Clause title")
    doc.add_paragraph("Special reels are returned to the maker.")
    return save(doc)


def _docx_nested() -> bytes:
    """A table in a table cell, an empty first cell, and a text box in both notations."""
    doc = Document()
    doc.add_heading("Cable data", 1)
    outer = add_table(doc, [["", "Early", "Late"], ["Hall 1", "14", ""], ["Hall 2", "", "7"]])
    inner = outer.cell(1, 2).add_table(rows=1, cols=2)
    inner.cell(0, 0).text, inner.cell(0, 1).text = "11 machines", "2 spare"
    content = f"<w:txbxContent><w:p>{_run('Ask the port office first.')}</w:p></w:txbxContent>"
    insert(doc, (
        f'<w:p {nsdecls("w")} xmlns:v="urn:schemas-microsoft-com:vml" '
        'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006" '
        'xmlns:wps="http://schemas.microsoft.com/office/word/2010/wordprocessingShape">'
        f"<w:r><mc:AlternateContent><mc:Choice Requires=\"wps\"><w:drawing><wps:wsp><wps:txbx>"
        f"{content}</wps:txbx></wps:wsp></w:drawing></mc:Choice><mc:Fallback><w:pict><v:shape>"
        f"<v:textbox>{content}</v:textbox></v:shape></w:pict></mc:Fallback></mc:AlternateContent>"
        "</w:r></w:p>"
    ))  # fmt: skip
    doc.add_paragraph(TESTING)
    return save(doc)


STOCK = [
    ["Article", "Shelf", "Stock"],
    *([f"A-{n}", f"S{n % 7}", str(n * 3)] for n in range(200, 290)),
]


def _docx_long_table() -> bytes:
    doc = Document()
    doc.add_heading("Stock list", 1)
    add_table(doc, STOCK)
    doc.add_heading("Orders", 1)
    doc.add_paragraph(TRANSPORT)
    return save(doc)


def _docx_persian() -> bytes:
    doc = Document()
    doc.add_heading("گزارش نگهداری", 1)
    doc.add_paragraph(t.FA[0])
    doc.add_heading("فروش شهرها", 1)
    add_table(doc, PERSIAN)
    doc.add_page_break()
    paragraph = doc.add_paragraph(t.FA[1])
    paragraph._p.get_or_add_pPr().append(paragraph._p.makeelement(qn("w:bidi"), {}))
    return save(doc)


def unseen_pdf() -> list[Case]:
    cable = [cell(row[0], CABLES[0][c], row[c]) for row in CABLES[1:] for c in (1, 2)]
    return [
        Case("u_column_table", "pdf", _column_table, checks(
            *cable, section("Cable types", "1100 kg"), section("Transport", "Forklifts lift"),
            section("Testing", "3.5 kilovolts"), order("both flanges", "3.5 kilovolts"),
        )),
        Case("u_two_tables", "pdf", _two_tables, checks(
            *cable, cell("Lindqvist", "Hall", "Hall 1"), cell("Sato", "Hall", "Hall 2"),
            cell("Sato", "Machines", "3"), section("Shift leads", "Sato"),
            section("Cable weights", "1100 kg", "Weights include the wooden reel."),
            order("Sato", "one week ahead", "1100 kg", "wooden reel"),
        )),
        Case("u_repeated_header", "pdf", _repeated_header_table, checks(
            *(cell(LOG[n][0], "Work done", LOG[n][2]) for n in (0, 19, 20, 39, 40, 54)),
            on_page(3, "55.03."), at_most(1, "Maintenance log"), at_most(0, "2/3"),
        )),
        Case("u_german_list", "pdf", _german_nested_list, checks(
            text("a) Protokoll der Sitzung", "b) Liste der Mitglieder", "c) Bericht der Kasse",
                 "\u2013 mit Anschrift und Telefonnummer"),
            section("\u00a7 7 Unterlagen", "Bericht der Kasse"), section("\u00a7 8 Fristen", "14 Tage"),
        ), "de"),
        Case("u_double_form", "pdf", _double_form, checks(
            text(*(f"{a} {b}" for a, b, _c, _d in PAIRS), *(f"{c} {d}" for _a, _b, c, d in PAIRS)),
            text(TESTING),
        )),
        Case("u_landscape", "pdf", _landscape, checks(
            *cable, text(STORAGE, TRANSPORT), order("48 hours", "1100 kg", "Forklifts lift"),
            section("Transport", "Forklifts lift"),
        )),
        Case("u_units_and_notes", "pdf", _units_and_notes, checks(
            at_most(0, "3,2004"), at_most(0, "19875"), text("940 m"), text("It was built in 1987"),
        )),
        Case("u_arabic_pages", "pdf", _arabic_pages, checks(
            text(*t.AR), section("الضغط", "إبلاغ المهندس"), at_most(1, "التقرير السنوي"),
            on_page(2, "إبلاغ المهندس"),
        ), "ar"),
        Case("u_persian_table", "pdf", _persian_table, checks(
            *(cell(row[0], PERSIAN[0][c], row[c]) for row in PERSIAN[1:] for c in (1, 2)),
            section("نگهداری", "بررسی می کند"), section("فروش شهرها", "رشت"),
        ), "fa"),
        Case("u_scanned_sections", "pdf", _scanned_sections, checks(
            *cable, section("Cable weights", "1100 kg"), section("Transport", "Forklifts lift"),
            text(STORAGE, TRANSPORT),
        )),
        Case("u_callout", "pdf", _callout, checks(
            section("Storage", "48 hours"), order("48 hours", "Caution", "Forklifts lift"),
            section("Transport", "Forklifts lift"),
        )),
        Case("u_choice_fields", "pdf", _choice_fields, checks(
            text("Department Accounting", "First day 3 August 2026"),
        )),
        Case("u_shared_images", "pdf", _shared_images, checks(
            text(STORAGE, TRANSPORT, TESTING), at_most(12, "Image on page"),
        )),
    ]  # fmt: skip


def unseen_office() -> list[Case]:
    spanish, persian = "\n\n".join(t.ES), "\n\n".join(t.FA)
    return [
        Case("u_docx_outline", "docx", _docx_outline, checks(
            section("1. Storage", "48 hours"), section("2. Transport", "both flanges"),
            text(f"2.1 {TRANSPORT}", f"2.2 {TESTING}", "a) Records in English", "b) Records in Dutch"),
            section("Special reels", "returned to the maker"),
        )),
        Case("u_docx_nested", "docx", _docx_nested, checks(
            cell("Hall 1", "Early", "14"), cell("Hall 2", "Late", "7"), cell("Hall 2", "Early", ""),
            text("11 machines", "2 spare", "Ask the port office first.", TESTING),
            at_most(1, "Ask the port office first."),
        )),
        Case("u_docx_long_table", "docx", _docx_long_table, checks(
            *(cell(STOCK[n][0], "Stock", STOCK[n][2]) for n in (1, 30, 60, 90)),
            *(cell(STOCK[n][0], "Shelf", STOCK[n][1]) for n in (45, 88)),
            section("Orders", "Forklifts lift"), section("Stock list", "A-289"),
        )),
        Case("u_docx_persian", "docx", _docx_persian, checks(
            text(*t.FA), section("گزارش نگهداری", "بررسی می کند"),
            *(cell(row[0], PERSIAN[0][c], row[c]) for row in PERSIAN[1:] for c in (1, 2)),
        ), "fa"),
        Case("u_txt_spanish_1252", "txt", lambda: spanish.encode("cp1252"), checks(text(*t.ES)), "es"),
        Case("u_txt_persian_utf16", "txt", lambda: persian.encode("utf-16"), checks(text(*t.FA)), "fa"),
        Case("u_txt_utf16_no_mark", "txt", lambda: spanish.encode("utf-16-le"), checks(text(*t.ES)), "es"),
    ]  # fmt: skip
