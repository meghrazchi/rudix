"""PDF layouts the pipeline was improved on. New hidden layouts belong in ``unseen``."""

from __future__ import annotations

import fitz  # type: ignore[import-untyped]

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

WARRANTY = (
    "The warranty covers defects of material and workmanship for a period of 24 months. It "
    "starts on the day of delivery and does not cover parts that wear out in normal use."
)
RETURNS = (
    "Goods may be returned within 30 days when they are unused and in their original packing. "
    "The buyer pays the freight unless the wrong article was delivered."
)
LIABILITY = (
    "Liability is limited to the value of the order. Indirect losses such as missed production "
    "are not refunded, except where the law does not allow this limit."
)
FEES = [
    ["Service", "Standard", "Express"],
    ["Repair", "40 EUR", "85 EUR"],
    ["Cleaning", "15 EUR", "28 EUR"],
    ["Inspection", "22 EUR", "49 EUR"],
]
REGIONS = [
    ["Region", "City", "Sales", "Staff"],
    ["North", "Hamburg", "410", "12"],
    ["", "Bremen", "275", "8"],
    ["", "Kiel", "190", "5"],
    ["South", "Munich", "520", "17"],
    ["", "Augsburg", "160", "4"],
]


def _table_between_sections() -> bytes:
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "1 Returns")
    y = draw.paragraph(page, y, RETURNS)
    y = draw.heading(page, y + 8, "2 Service fees")
    y = draw.paragraph(page, y, "All fees are net prices per device:")
    y = draw.table(page, y, FEES, [70, 190, 300, 410])
    y = draw.heading(page, y + 8, "3 Liability")
    draw.paragraph(page, y, LIABILITY)
    return draw.finish(doc)


def _merged_cells() -> bytes:
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Sales by region")
    y = draw.paragraph(page, y, "The figures are units sold in the first half of the year.")
    draw.table(page, y, REGIONS, [70, 170, 280, 360, 440], skip=((2, 0), (3, 0), (5, 0)))
    return draw.finish(doc)


PARTS = [[f"P-{100 + n}", f"Bearing type {n}", str(7 * n + 3), f"{n + 2}.50"] for n in range(48)]
PART_HEADER = ["Part no.", "Description", "Stock", "Price"]


def _table_over_pages() -> bytes:
    """A running header above and a page number below the table on both pages."""
    doc = fitz.open()
    edges = [70, 160, 320, 400, 480]
    for number, rows in enumerate(([PART_HEADER, *PARTS[:30]], PARTS[30:]), start=1):
        page = draw.new_page(doc)
        page.insert_text((70, 40), "Spare parts catalogue", fontsize=9)
        y = 70.0
        if number == 1:
            y = draw.paragraph(page, y, "Stock on 1 October. Prices in EUR without tax.")
        y = draw.table(page, y, rows, edges, height=22)
        if number == 2:
            draw.paragraph(page, y, "Orders are shipped on the next working day.")
        page.insert_text((290, 815), f"Page {number} of 2", fontsize=9)
    return draw.finish(doc)


STEPS = [
    "Switch off the main power supply and lock the switch.",
    "Wait at least five minutes until the capacitors are discharged, then check with a meter "
    "that no voltage is left at the terminals.",
    "Remove the four screws of the cover.",
]
GEAR = ["Safety goggles", "Insulated gloves class 0", "Voltage tester up to 1000 V"]


def _word_lists() -> bytes:
    """Marks and text of list items are separate pieces, as word processors write them."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Replacing the fuse")
    y = draw.paragraph(page, y, "Work in this order:")
    for number, step in enumerate(STEPS, start=1):
        y = draw.item(page, y, f"{number}.", step)
    y = draw.heading(page, y + 14, "Required equipment")
    for name in GEAR:
        y = draw.item(page, y, "\u2022", name)
    y = draw.heading(page, y + 14, "Disposal")
    draw.paragraph(page, y, "Old fuses contain silver and are collected in the red box.")
    return draw.finish(doc)


def _tabbed_headings() -> bytes:
    """Numbered headings whose number and title are separate pieces."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = 80.0
    parts = (
        ("4.1", "Warranty", WARRANTY),
        ("4.2", "Returns", RETURNS),
        ("4.3", "Liability", LIABILITY),
    )
    for number, title, body in parts:
        page.insert_text((70, y), number, fontsize=12, fontname="hebo")
        page.insert_text((110, y), title, fontsize=12, fontname="hebo")
        y = draw.paragraph(page, y + 20, body) + 8
    return draw.finish(doc)


FORM = [("Contract number", "K-2291-B"), ("Customer", "Harbour Logistics Ltd"),
        ("Start of term", "1 April 2025"), ("Notice period", "3 months")]  # fmt: skip


def _form() -> bytes:
    """Labels left and values right, all labels written to the file before the values."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Contract data")
    for index, (label, _value) in enumerate(FORM):
        page.insert_text((70, y + index * 22), label, fontsize=10.5)
    for index, (_label, value) in enumerate(FORM):
        page.insert_text((240, y + index * 22), value, fontsize=10.5)
    draw.paragraph(page, y + 110, WARRANTY)
    return draw.finish(doc)


def _out_of_order() -> bytes:
    """The parts of the page stand in the file in another order than on the page."""
    doc = fitz.open()
    page = draw.new_page(doc)
    draw.paragraph(page, 500, LIABILITY)
    draw.heading(page, 480, "Liability")
    draw.paragraph(page, 100, WARRANTY)
    draw.heading(page, 80, "Warranty")
    draw.paragraph(page, 300, RETURNS)
    draw.heading(page, 280, "Returns")
    return draw.finish(doc)


def _columns() -> bytes:
    """Two columns under a wide title, each with a heading, and a table below them."""
    doc = fitz.open()
    page = draw.new_page(doc)
    draw.heading(page, 70, "Terms of delivery and service for business customers", size=15)
    for x, title, body in ((60, "Returns", RETURNS), (310, "Liability", LIABILITY)):
        y = draw.heading(page, 110, title, x=x)
        y = draw.paragraph(page, y, body, x=x, right=x + 225)
        draw.paragraph(page, y, WARRANTY, x=x, right=x + 225)
    y = draw.heading(page, 420, "Fees")
    draw.table(page, y, FEES, [70, 190, 300, 410])
    return draw.finish(doc)


def _offset_page_numbers() -> bytes:
    """A cover without number, so the printed number is one behind; a header that alternates."""
    doc = fitz.open()
    draw.heading(draw.new_page(doc), 300, "Employee handbook 2025", size=22)
    bodies = (WARRANTY, RETURNS, LIABILITY) * 3
    for number, body in enumerate(bodies, start=1):
        page = draw.new_page(doc)
        header = "Employee handbook 2025" if number % 2 else "Harbour Logistics Ltd"
        page.insert_text((70, 40), header, fontsize=9)
        y = draw.heading(page, 80, f"Chapter {number}")
        draw.paragraph(page, y, f"Case {number * 111}. {body}")
        page.insert_text((295, 815), str(number), fontsize=9)
    return draw.finish(doc)


def _footnotes() -> bytes:
    """Raised note numbers must not become digits of the number they follow."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Annual result")
    for before, mark, after in (
        ("Revenue rose to 125", "1", " million euros."),
        ("The loss was 48", "2", " thousand euros."),
    ):
        x = 70.0
        for part, size, up in ((before, 10.5, 0), (mark, 6.5, 4), (after, 10.5, 0)):
            page.insert_text((x, y - up), part, fontsize=size)
            x += fitz.get_text_length(part, "helv", size)
        y += 24
    page.draw_line((70, 740), (200, 740))
    for index, note in enumerate(("Without the sale of the port.", "After tax.")):
        page.insert_text((70, 751 + index * 13), str(index + 1), fontsize=6)
        page.insert_text((76, 755 + index * 13), note, fontsize=8.5)
    return draw.finish(doc)


def _filled_form() -> bytes:
    """Values typed into form fields are part of what the reader sees."""
    doc = fitz.open()
    page = draw.new_page(doc)
    y = draw.heading(page, 80, "Travel expense claim")
    y = draw.paragraph(page, y, "Fill in one form for every journey and keep all receipts.")
    for label, value in (
        ("Name", "Miriam Falk"),
        ("Destination", "Rotterdam"),
        ("Amount", "318.40 EUR"),
    ):
        page.insert_text((70, y), label, fontsize=10.5)
        field = fitz.Widget()
        field.field_type = fitz.PDF_WIDGET_TYPE_TEXT
        field.field_name = label
        field.field_value = value
        field.rect = fitz.Rect(200, y - 12, 420, y + 5)
        page.add_widget(field)
        y += 26
    return draw.finish(doc)


def pdf_cases() -> list[Case]:
    fees = [cell(row[0], FEES[0][c], row[c]) for row in FEES[1:] for c in (1, 2)]
    return [
        Case("table_between_sections", "pdf", _table_between_sections, checks(
            text(RETURNS, LIABILITY), *fees,
            section("2 Service fees", "85 EUR", "49 EUR"), section("3 Liability", "Indirect losses"),
            order("All fees are net", "Inspection", "3 Liability", "Indirect losses"),
        )),
        Case("merged_cells", "pdf", _merged_cells, checks(
            cell("Bremen", "Region", "North"), cell("Kiel", "Region", "North"),
            cell("Augsburg", "Region", "South"), cell("Kiel", "Sales", "190"),
            cell("Munich", "Staff", "17"), section("Sales by region", "Augsburg"),
        )),
        Case("table_over_pages", "pdf", _table_over_pages, checks(
            *(cell(PARTS[n][0], "Stock", PARTS[n][2]) for n in (0, 14, 29, 30, 33, 47)),
            *(cell(PARTS[n][0], "Price", PARTS[n][3]) for n in (5, 30, 31, 46)),
            on_page(2, "P-130", "P-147"), at_most(1, "Spare parts catalogue"),
            at_most(0, "Page 2 of 2"), order("P-147", "Orders are shipped"),
        )),
        Case("word_lists", "pdf", _word_lists, checks(
            text(*(f"{n}. {step}" for n, step in enumerate(STEPS, start=1))),
            text(*(f"\u2022 {name}" for name in GEAR)),
            section("Required equipment", *GEAR), section("Disposal", "Old fuses contain silver"),
        )),
        Case("tabbed_headings", "pdf", _tabbed_headings, checks(
            section("4.1 Warranty", "24 months"), section("4.2 Returns", "within 30 days"),
            section("4.3 Liability", "Indirect losses"), text(WARRANTY, RETURNS, LIABILITY),
        )),
        Case("form", "pdf", _form, checks(
            text(*(f"{label} {value}" for label, value in FORM)), text(WARRANTY),
        )),
        Case("out_of_order", "pdf", _out_of_order, checks(
            section("Warranty", "24 months"), section("Returns", "within 30 days"),
            section("Liability", "Indirect losses"),
            order("24 months", "within 30 days", "Indirect losses"),
        )),
        Case("columns", "pdf", _columns, checks(
            section("Returns", "within 30 days"), section("Liability", "Indirect losses"),
            text(RETURNS, LIABILITY), *fees, section("Fees", "49 EUR"),
            order("within 30 days", "Indirect losses", "Inspection"),
        )),
        Case("offset_page_numbers", "pdf", _offset_page_numbers, checks(
            at_most(2, "Employee handbook 2025"), at_most(1, "Harbour Logistics Ltd"),
            *(section(f"Chapter {n}", f"Case {n * 111}.") for n in (1, 5, 9)),
            *(on_page(n + 1, f"Case {n * 111}.") for n in (1, 9)),
            at_most(0, "in normal use. 1"), at_most(0, "limit. 9"),
        )),
        Case("footnotes", "pdf", _footnotes, checks(
            at_most(0, "1251"), at_most(0, "482"), text("Without the sale of the port."),
            text("Revenue rose to 125", "The loss was 48"),
        )),
        Case("filled_form", "pdf", _filled_form, checks(
            text("Name Miriam Falk", "Destination Rotterdam", "Amount 318.40 EUR"),
        )),
    ]  # fmt: skip
