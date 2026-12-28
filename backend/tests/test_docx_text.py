"""DOCX: what Word shows but does not store as text, and damaged or hostile files."""

from __future__ import annotations

from io import BytesIO
from typing import Any

import pytest
from docx import Document
from docx.opc.constants import RELATIONSHIP_TYPE
from docx.opc.packuri import PackURI
from docx.opc.part import Part
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from app.domains.documents.extraction import docx_text
from app.domains.documents.extraction.docx_numbering import Numbering, Styles
from app.domains.documents.extraction.docx_text import DocxBlock, DocxReader
from app.domains.documents.services.text_extraction import iter_text_sections

NS = nsdecls("w")


def _root(name: str, content: str) -> Any:
    return parse_xml(f"<w:{name} {NS}>{content}</w:{name}>")


def _run(text: str) -> str:
    return f'<w:r><w:t xml:space="preserve">{text}</w:t></w:r>'


def _p(text: str = "", properties: str = "") -> str:
    return f"<w:p><w:pPr>{properties}</w:pPr>{_run(text) if text else ''}</w:p>"


def _document(content: str) -> Any:
    document = Document()
    for element in _root("body", content):
        document.element.body.insert(len(document.element.body) - 1, element)
    return document


def _read(content: str) -> list[DocxBlock]:
    return list(DocxReader(_document(content)).blocks())


def _texts(content: str) -> list[str]:
    return [block.text for block in _read(content)]


def _cell(text: str, properties: str = "") -> str:
    return f"<w:tc><w:tcPr>{properties}</w:tcPr>{_p(text)}</w:tc>"


def _table(*rows: str) -> str:
    return "<w:tbl>" + "".join(f"<w:tr>{row}</w:tr>" for row in rows) + "</w:tbl>"


def _add_part(document: Any, kind: str, content: bytes) -> None:
    part = Part(PackURI(f"/word/{kind}.xml"), "application/xml", content, document.part.package)
    document.part.relate_to(part, f"{RELATIONSHIP_TYPE.FOOTNOTES.rpartition('/')[0]}/{kind}")


# -- paragraphs ------------------------------------------------------------------------------


def test_special_characters_and_hidden_text() -> None:
    content = (
        f"<w:p>{_run('a')}<w:r><w:tab/></w:r>{_run('b')}<w:r><w:br/></w:r>{_run('c')}"
        "<w:r><w:noBreakHyphen/></w:r><w:r><w:t/></w:r>"
        "<w:r><w:instrText>PAGE</w:instrText></w:r><!-- remark --></w:p>"
        f"<w:customXml>{_p('inside')}</w:customXml>{_p()}<w:bookmarkEnd/>"
    )
    assert _texts(content) == ["a\tb\nc-", "inside"]


def test_a_text_box_is_read_once() -> None:
    box = f"<w:txbxContent>{_p('Keep dry.')}</w:txbxContent>"
    names = 'xmlns:mc="http://schemas.openxmlformats.org/markup-compatibility/2006"'
    content = (
        f"<w:p><w:r><mc:AlternateContent {names}><mc:Choice>{box}</mc:Choice>"
        f"<mc:Fallback>{box}</mc:Fallback></mc:AlternateContent>"
        f"<mc:AlternateContent {names}/></w:r>{_run('Order')}</w:p>"
    )
    assert _texts(content) == ["Order", "Keep dry."]


def test_notes_stand_after_their_paragraph() -> None:
    document = _document(
        f"<w:p>{_run('The fee is 125')}<w:r><w:footnoteReference w:id='2'/></w:r>"
        "<w:r><w:footnoteReference w:id='3'/></w:r><w:r><w:footnoteReference w:id='9'/></w:r>"
        "<w:r><w:endnoteReference w:id='2'/></w:r></w:p>"
    )
    notes = (
        f'<w:footnote w:type="separator" w:id="0">{_p("line")}</w:footnote>'
        f'<w:footnote w:id="2">{_p("Without tax.")}</w:footnote><w:footnote w:id="3"/>'
    )
    _add_part(document, "footnotes", f"<w:footnotes {NS}>{notes}</w:footnotes>".encode())
    assert [b.text for b in DocxReader(document).blocks()] == [
        "The fee is 125\u00b9\u00b2",
        "[Note 1] Without tax.",
    ]


def test_a_damaged_part_does_not_stop_the_text() -> None:
    document = _document(_p("Text"))
    _add_part(document, "footnotes", b"<w:footnotes")
    assert [b.text for b in DocxReader(document).blocks()] == ["Text"]


def test_headings_have_a_level_and_contents_are_left_out() -> None:
    document = Document()
    document.add_heading("Agreement", 0)
    document.add_heading("Costs\nand times", 1)
    document.add_paragraph("Text")
    contents = document.styles.add_style("toc 1", 1)
    document.add_paragraph("Costs 3", style=contents)
    stream = BytesIO()
    document.save(stream)
    sections = list(iter_text_sections(file_type="docx", content=stream.getvalue()))
    assert [(s.page_number, s.text, s.heading_level) for s in sections] == [
        (1, "Agreement", 1),
        (2, "Costs and times", 2),
        (3, "Text", None),
    ]


def test_a_list_item_has_its_number() -> None:
    document = Document()
    document.add_paragraph("Open the valve", style="List Number")
    document.add_paragraph("", style="List Number")
    document.add_paragraph("Gloves", style="List Bullet")
    texts = [block.text for block in DocxReader(document).blocks()]
    assert texts == ["1. Open the valve", "\u2022 Gloves"]


# -- tables ----------------------------------------------------------------------------------


def test_frames_are_text_and_not_tables() -> None:
    one_row = _table(_cell("left") + _cell("right"))
    one_column = _table(_cell("a"), _cell("b"))
    space = (
        '<w:tbl><w:tr><w:trPr><w:gridBefore w:val="1"/></w:trPr>' + _cell("c") + "</w:tr></w:tbl>"
    )
    assert _texts(one_row + one_column + space) == ["left", "right", "a", "b", "c"]


def test_merged_cells_missing_cells_and_nested_tables() -> None:
    restart, on = '<w:vMerge w:val="restart"/>', "<w:vMerge/>"
    nested = _table(_cell("x") + _cell("y"))
    rows = [
        _cell("Region") + _cell("Town") + _cell("Note|s"),
        _cell("North", restart) + _cell("Kiel") + _cell("1"),
        _cell("", on) + _cell("Bremen"),
        _cell("L" * 90, restart) + f"<w:tc>{nested}<w:sdt/></w:tc>" + _cell("3"),
        _cell("", on) + _cell("both", '<w:gridSpan w:val="2"/>'),
        _cell("") + _cell(""),
        f"<w:trPr><w:del/></w:trPr>{_cell('gone')}",
        f'<w:trPr><w:gridBefore w:val="1"/></w:trPr>{_cell("Ulm")}{_cell("5")}<w:bookmarkEnd/>',
    ]
    assert _texts(_table(*rows)) == [
        "\n".join(
            [
                "| Region | Town | Note\\|s |",
                "| --- | --- | --- |",
                "| North | Kiel | 1 |",
                "| North | Bremen |  |",
                f"| {'L' * 90} | x, y | 3 |",
                "|  | both |  |",
                "|  | Ulm | 5 |",
            ]
        )
    ]


def test_empty_tables_give_nothing() -> None:
    assert _texts("<w:tbl/>" + _table(_cell("") + _cell(""), _cell("") + _cell(""))) == []


def test_a_cell_that_goes_on_from_nothing_is_empty() -> None:
    on = "<w:vMerge/>"
    assert _texts(_table(_cell("a", on) + _cell("b"), _cell("c") + _cell("d"))) == [
        "|  | b |\n| --- | --- |\n| c | d |"
    ]


def test_a_table_too_wide_for_a_grid_is_read_row_by_row(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(docx_text, "_MAX_GRID", 3)
    gap = '<w:trPr><w:gridBefore w:val="1"/></w:trPr>'
    rows = [_cell("a") + _cell("b"), gap + _cell("c") + _cell(""), _cell("")]
    assert _texts(_table(*rows)) == ["a | b", "c"]


# -- numbers and styles ----------------------------------------------------------------------


def _level(index: int | str, form: str, pattern: str, extra: str = "") -> str:
    return (
        f'<w:lvl w:ilvl="{index}"><w:numFmt w:val="{form}"/><w:lvlText w:val="{pattern}"/>'
        f"{extra}</w:lvl>"
    )


def _numbered(number: str, level: int | None = 0) -> Any:
    place = "" if level is None else f'<w:ilvl w:val="{level}"/>'
    return _root("p", f'<w:pPr><w:numPr>{place}<w:numId w:val="{number}"/></w:numPr></w:pPr>')


NO_STYLES = Styles(_root("styles", ""))


def _numbering(levels: str, numbers: str = "", styles: Styles = NO_STYLES) -> Numbering:
    lists = f'<w:abstractNum w:abstractNumId="7">{levels}</w:abstractNum>'
    first = '<w:num w:numId="1"><w:abstractNumId w:val="7"/></w:num>'
    return Numbering(_root("numbering", lists + first + numbers), styles)


def test_nested_numbers_count_like_word() -> None:
    numbering = _numbering(
        _level(0, "decimal", "%1.") + _level(1, "lowerLetter", "%1.%2)") + _level(2, "none", "")
    )
    places = [0, 1, 1, 0, 1, 2]
    marks = [numbering.mark(_numbered("1", level), None) for level in places]
    assert marks == ["1.", "1.a)", "1.b)", "2.", "2.a)", ""]
    assert numbering.mark(_numbered("1", 5), None) == ""
    assert numbering.mark(_numbered("99"), None) == ""
    assert numbering.mark(_root("p", ""), None) == ""


def test_a_second_list_goes_on_or_starts_again() -> None:
    again = (
        '<w:num w:numId="2"><w:abstractNumId w:val="7"/></w:num>'
        '<w:num w:numId="3"><w:abstractNumId w:val="7"/><w:lvlOverride w:ilvl="0">'
        '<w:startOverride w:val="1"/></w:lvlOverride><w:lvlOverride w:ilvl="1"/></w:num>'
    )
    numbering = _numbering(_level(0, "decimal", "%1.", '<w:start w:val="4"/>'), again)
    order = ["1", "2", "3", "3", "1"]
    assert [numbering.mark(_numbered(n), None) for n in order] == ["4.", "5.", "1.", "2.", "3."]


def test_a_number_of_a_level_that_did_not_come_yet() -> None:
    numbering = _numbering(_level(1, "decimal", "%1.%2.%3") + _level(2, "decimal", "%3"))
    assert numbering.mark(_numbered("1", 1), None) == ".1.1"


@pytest.mark.parametrize(
    ("form", "start", "mark"),
    [
        ("bullet", 1, "\u2022"),
        ("decimalZero", 3, "03"),
        ("lowerLetter", 28, "bb"),
        ("upperLetter", 2, "B"),
        ("lowerRoman", 49, "xlix"),
        ("upperRoman", 14, "XIV"),
        ("upperRoman", 0, "0"),
        ("lowerLetter", 0, "0"),
        # Written out, these would fill the memory.
        ("lowerRoman", 10**12, "1000000000000"),
        ("lowerLetter", 10**12, "1000000000000"),
    ],
)
def test_number_formats(form: str, start: int, mark: str) -> None:
    numbering = _numbering(_level(0, form, "%1", f'<w:start w:val="{start}"/>'))
    assert numbering.mark(_numbered("1", None), None) == mark


def _style(key: str, name: str = "", parent: str = "", properties: str = "") -> str:
    based = f'<w:basedOn w:val="{parent}"/>' if parent else ""
    named = f'<w:name w:val="{name}"/>' if name else ""
    kept = f"<w:pPr>{properties}</w:pPr>" if properties else ""
    return f'<w:style w:styleId="{key}">{named}{based}{kept}</w:style>'


def test_heading_levels_come_from_styles_and_outline_levels() -> None:
    styles = Styles(
        _root(
            "styles",
            _style("T", "Title")
            + _style("H7", "heading 7")
            + _style("Mine", "My heading", "Outline")
            + _style("Outline", "", "", '<w:outlineLvl w:val="1"/>')
            + _style("A", "a", "B")
            + _style("B", "b", "A", "<w:keepNext/>"),
        )
    )
    plain = _root("p", "")
    levels = {key: styles.heading_level(plain, key) for key in ("T", "H7", "Mine", "A", "none")}
    assert levels == {"T": 1, "H7": 6, "Mine": 3, "A": None, "none": None}
    own = _root("p", '<w:pPr><w:outlineLvl w:val="9"/></w:pPr>')
    assert styles.heading_level(own, "T") is None
    assert styles.name("T") == "Title" and styles.name(None) == ""


def test_list_numbers_come_from_the_style() -> None:
    numbered = '<w:numPr><w:numId w:val="1"/></w:numPr>'
    styles = Styles(
        _root(
            "styles",
            _style("Linked", "l", "", numbered)
            + _style("Child", "c", "Empty")
            + _style("Empty", "e", "Plain", '<w:numPr><w:ilvl w:val="0"/></w:numPr>')
            + _style("Plain", "p", "", numbered),
        )
    )
    numbering = _numbering(
        _level(0, "decimal", "%1.") + _level("x1", "decimal", "%1.")
        + _level(1, "lowerLetter", "%2)", '<w:pStyle w:val="Linked"/>'),
        "",
        styles,
    )  # fmt: skip
    plain = _root("p", "")
    assert numbering.mark(plain, "Child") == "1."
    assert numbering.mark(plain, "Linked") == "a)"
    assert numbering.mark(plain, "Unknown") == ""


def test_a_file_without_numbering() -> None:
    assert Numbering(None, NO_STYLES).mark(_numbered("1"), None) == ""


def test_an_external_part_is_not_opened() -> None:
    document = _document(_p("Text"))
    kind = f"{RELATIONSHIP_TYPE.FOOTNOTES.rpartition('/')[0]}/footnotes"
    document.part.relate_to("https://example.invalid/notes.xml", kind, is_external=True)
    assert docx_text._part(document, "footnotes") is None
    assert qn("w:p") in {child.tag for child in document.element.body}
