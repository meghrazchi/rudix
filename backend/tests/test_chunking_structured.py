"""Structured chunking: headings, clauses, lists, tables, messages, pages, and sizes."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import pytest

from app.domains.documents.chunking.config import ChunkingProfileConfig
from app.domains.documents.chunking.protocol import ChunkPayload
from app.domains.documents.chunking.strategies.structured import StructuredStrategy
from app.domains.documents.chunking.structure import StructBlock, StructureParser
from app.workers.ingestion.pages import ChunkPage

DOCUMENT = UUID(int=1)
SENTENCE = "The operator checks the pressure of the pump before every shift and notes it."


def _pages(texts: Sequence[str], blocks: Sequence[Any] = ()) -> list[ChunkPage]:
    return [
        ChunkPage(number, text, len(text), tuple(blocks))
        for number, text in enumerate(texts, start=1)
    ]


def _blocks(*texts: str, paged: bool = True) -> list[tuple[str, str, int]]:
    found = StructureParser(_pages(texts), paged=paged).parse()
    return [(block.kind, block.text, block.level) for block in found]


def _parsed(*texts: str, paged: bool = True) -> list[StructBlock]:
    return StructureParser(_pages(texts), paged=paged).parse()


async def _chunks(
    *texts: str, size: int = 60, overlap: int = 20, file_type: str = "pdf", blocks: Any = ()
) -> list[ChunkPayload]:
    strategy = StructuredStrategy(
        chunk_size_tokens=size,
        chunk_overlap_tokens=overlap,
        embedding_model="text-embedding-3-small",
        index_version="v1",
        file_type=file_type,
    )
    chunks = await strategy.chunk(document_id=DOCUMENT, pages=_pages(texts, blocks))
    assert all(chunk.token_count <= size for chunk in chunks)
    assert [chunk.chunk_index for chunk in chunks] == list(range(len(chunks)))
    return chunks


# -- structure -----------------------------------------------------------------------------


def test_markdown_and_underlined_headings() -> None:
    assert _blocks("# Guide #\n## Setup\nText here.\n\nUsage\n=====\nMore\n\nSmall\n---\nEnd") == [
        ("heading", "Guide", 1),
        ("heading", "Setup", 2),
        ("paragraph", "Text here.", 0),
        ("heading", "Usage", 1),
        ("paragraph", "More", 0),
        ("heading", "Small", 2),
        ("paragraph", "End", 0),
    ]


def test_numbered_headings_and_numbered_clauses() -> None:
    blocks = _blocks(
        "Service Agreement\n\n1. Scope\n1.1 The provider runs the service.\n"
        "1.2 The customer pays the fee.\n\n2. Term\nThe agreement runs for two years."
    )
    assert blocks == [
        ("heading", "Service Agreement", 1),
        ("heading", "1. Scope", 2),
        ("list", "1.1 The provider runs the service.", 0),
        ("list", "1.2 The customer pays the fee.", 0),
        ("heading", "2. Term", 2),
        ("paragraph", "The agreement runs for two years.", 0),
    ]


def test_short_numbered_items_are_a_list_not_headings() -> None:
    kinds = [kind for kind, _, _ in _blocks("Buy the parts:\n1. Pump\n2. Valve\n3. Hose")]
    assert kinds == ["paragraph", "list", "list", "list"]
    # A lower case body and a number at the very end are no headings either.
    assert _blocks("1. pump\nText follows here")[0][0] == "list"
    assert _blocks("Text before the end.\n\n7. Last")[-1][0] == "list"


@pytest.mark.parametrize(
    "marks",
    [("-", "-", "-"), ("1.", "2.", "3."), ("4.1", "4.2", "4.3"), ("a)", "b)", "c)")],
)
def test_items_of_equal_length_stay_apart(marks: tuple[str, ...]) -> None:
    text = "\n".join(f"{mark} check the pressure of the feed pump" for mark in marks)
    assert [kind for kind, _, _ in _blocks(text)] == ["list"] * 3


@pytest.mark.parametrize(
    ("before", "after"),
    [("- a dash", "31. March"), ("1. one", "5. five"), ("4.1 one", "5.2 two"), ("a) one", "x) no")],
)
def test_a_number_that_does_not_go_on_with_the_list_is_text(before: str, after: str) -> None:
    text = f"{before} item whose line is as wide as the page\n{after} still belongs to the item"
    assert len(_blocks(text)) == 1


def test_a_bullet_sign_always_starts_an_item() -> None:
    text = "A line that is as wide as the page and goes\n• first\n• second"
    assert [kind for kind, _, _ in _blocks(text)] == ["paragraph", "list", "list"]


def test_a_wrapped_line_that_starts_with_a_number_is_text() -> None:
    text = (
        "The oil of the pump has to be changed by the operator every\n"
        "88 Hours of use\nor once a year, whichever is earlier. The licence ends on\n"
        "31. March 2027 for all customers."
    )
    ((kind, joined, _level),) = _blocks(text)
    assert kind == "paragraph" and "every 88 Hours" in joined and "on 31. March" in joined


@pytest.mark.parametrize(
    "title",
    [
        "Article 7 Liability",
        "\u00a7 5 K\u00fcndigung",
        "\u0645\u0627\u062f\u0647 \u06f4 \u0645\u062f\u062a",
        "SAFETY RULES",
    ],
)
def test_named_parts_and_capitals_are_headings(title: str) -> None:
    blocks = _blocks(f"Intro text that is long enough to be a paragraph.\n{title}\nThe text of it.")
    assert [kind for kind, _, _ in blocks] == ["paragraph", "heading", "paragraph"]


def test_titles_between_blank_lines() -> None:
    text = "Handbook\n\nPaid leave\n\nEmployees get twenty days of leave.\n\nNot a title\nbut text"
    assert [(kind, level) for kind, _, level in _blocks(text)] == [
        ("heading", 1),
        ("heading", 2),
        ("paragraph", 0),
        ("paragraph", 0),
    ]
    # After numbered headings an unnumbered title is nested below them.
    numbered = _blocks("1. Scope\nText of the scope.\n\nDetails\n\nLonger text about the details.")
    assert ("heading", "Details", 6) in numbered
    # Figures, lower case, and a line after text without a gap are not titles.
    for line in ("12.50 / 13.00", "lower case"):
        assert _blocks(f"Some text first.\n\n{line}\n\nLonger text after this line.")[1][0] != (
            "heading"
        )
    assert _blocks("Some text first.\nTitle Like\n\nLonger text after this line.")[1][0] != (
        "heading"
    )


def test_docx_paragraphs_use_the_next_paragraph() -> None:
    blocks = _blocks("Leave", "Employees get twenty days of paid leave.", paged=False)
    assert [kind for kind, _, _ in blocks] == ["heading", "paragraph"]


def test_tables_code_messages_and_marks() -> None:
    blocks = _parsed(
        "| a | b |\n| --- | --- |\n| 1 | 2 |\nAfter the table.\n\nname | price\npump | 5\n\n"
        "```\ncode | x\n\nend\n```\n~\n2026-01-05 09:12 Ana: hello\n10:15 Ben: hi there\n- item"
    )
    assert [(block.kind, block.header_rows) for block in blocks] == [
        ("table", 2),
        ("paragraph", 0),
        ("table", 1),
        ("code", 0),
        ("message", 0),
        ("message", 0),
        ("list", 0),
    ]


def test_running_lines_and_page_numbers_are_removed() -> None:
    body = "This paragraph belongs to page {} and says something useful."
    pages = [
        f"Pump manual\n\n{body.format(n)}\n\nACME internal\nPage {n} of 4" for n in range(1, 5)
    ]
    texts = [text for _, text, _ in _blocks(*pages)]
    assert texts == ["Pump manual", *(body.format(n) for n in range(1, 5))]
    # Lines that differ in more than the page number are text: totals, steps.
    totals = [f"Step {n}\n\n{SENTENCE}\n\nTotal {n * 100 + 7} EUR" for n in range(1, 5)]
    found = " ".join(text for _, text, _ in _blocks(*totals))
    assert all(f"Step {n}" in found and f"Total {n * 100 + 7} EUR" in found for n in range(1, 5))
    # A number that is not the page number stays.
    assert _blocks("Total amount in EUR is given below here:\n\n250")[-1][1] == "250"
    assert _blocks(f"{SENTENCE}\n\n{'x' * 95} 1/1")[-1][1].endswith("1/1")


def test_a_paragraph_goes_on_after_a_page_break() -> None:
    first, second = _parsed("The fee has to be paid within", "30 days after the invoice.")
    assert not first.continued and second.continued
    assert not _parsed(f"{SENTENCE}\n\nIt ends.", "New text.")[-1].continued
    tables = _parsed("| a | b |\n| 1 | 2 |", "| 3 | 4 |")
    assert tables[1].continued
    assert _blocks("", "") == []


# -- chunks --------------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sections_keep_their_heading_and_path() -> None:
    long = " ".join([SENTENCE] * 5)
    chunks = await _chunks(f"Manual\n\n1. Start\n{long}\n\n2. Stop\n{SENTENCE}")
    assert chunks[0].text.startswith("Manual\n1. Start\n")
    assert all(chunk.text.startswith("1. Start\n") for chunk in chunks[1:-1])
    assert chunks[1].section_path == "Manual > 1. Start"
    assert chunks[-1].text.startswith("2. Stop\n")
    # Whole sentences, with the last one repeated after a cut.
    assert all(chunk.text.endswith(".") for chunk in chunks)


def _kept(*pages: str) -> str:
    return " ".join(" ".join(block.text for block in _parsed(*pages)).split())


def test_printed_page_numbers_need_not_be_the_place_in_the_file() -> None:
    words = ["alpha", "beta", "gamma", "delta"]
    top = [f"{number + 5}\nThe {word} pump runs." for number, word in enumerate(words)]
    assert _kept(*top) == " ".join(f"The {word} pump runs." for word in words)
    low = [f"The {word} pump runs.\nPage {number + 5}" for number, word in enumerate(words)]
    assert _kept(*low, "The last pump runs.\n77").endswith("The last pump runs. 77")
    assert "Page" not in _kept(*low)
    # A number that does not follow the others is text.
    assert _kept(*top, "44\nThe last pump runs.").endswith("44 The last pump runs.")


def test_running_lines_of_left_and_right_pages() -> None:
    names = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta"]
    pages = [
        f"{'Pump manual' if index % 2 else 'Chapter on seals'}\nThe {name} pump runs.\n"
        "[Image on page 1]"
        for index, name in enumerate(names)
    ]
    text = _kept(*pages)
    assert text.count("Pump manual") == 1 and text.count("Chapter on seals") == 1
    assert all(name in text for name in names)


def test_a_heading_style_decides_over_the_text() -> None:
    texts = ["exceptions.", "Opened software is\nexcluded."]
    pages = [
        ChunkPage(number, text, len(text), (), level)
        for number, (text, level) in enumerate(zip(texts, (3, None), strict=True), start=1)
    ]
    blocks = StructureParser(pages, paged=False).parse()
    assert [(b.kind, b.text, b.level) for b in blocks] == [
        ("heading", "exceptions.", 3),
        ("paragraph", "Opened software is excluded.", 0),
    ]


@pytest.mark.asyncio
async def test_long_table_repeats_its_header() -> None:
    rows = "\n".join(f"| P-{number} | {number}.50 EUR |" for number in range(30))
    text = f"| Part | Price |\n| --- | --- |\n{rows}"
    chunks = await _chunks(text)
    assert len(chunks) > 3
    for chunk in chunks:
        assert chunk.text.startswith("| Part | Price |\n| --- | --- |\n")
        assert chunk.block_type == "table"
        (region,) = chunk.source_regions or []
        last = chunk.text.split("\n")[-1]
        assert text[region["start"] : region["end"]].endswith(last)
    found = [line for chunk in chunks for line in chunk.text.split("\n")[2:]]
    assert found == rows.split("\n")


@pytest.mark.asyncio
async def test_table_with_a_wide_header_or_row() -> None:
    wide = " | ".join(f"Column number {number}" for number in range(12))
    chunks = await _chunks(f"| {wide} |\n| 1 | 2 |\n| {'word ' * 90}|\n| 5 | 6 |")
    assert "| 5 | 6 |" in chunks[-1].text


@pytest.mark.asyncio
async def test_list_after_a_lead_in_line() -> None:
    items = "\n".join(f"- item {number} of the list is described here" for number in range(12))
    chunks = await _chunks(f"The delivery contains:\n{items}")
    assert len(chunks) > 1
    assert all(chunk.text.startswith("The delivery contains:\n") for chunk in chunks)
    # A long introduction is not repeated.
    long = f"{'The delivery of the pump contains these parts and ' * 5}more:"
    chunks = await _chunks(f"{long}\n{items}")
    assert not chunks[-1].text.startswith("The delivery")


@pytest.mark.asyncio
async def test_messages_repeat_the_last_one() -> None:
    lines = [f"2026-01-05 09:{n:02d} Ana: message {n} about the pump" for n in range(10)]
    chunks = await _chunks("\n".join(lines))
    assert chunks[1].text.split("\n")[0] == chunks[0].text.split("\n")[-1]
    assert chunks[0].block_type == "paragraph"
    # Without room for it there is no overlap.
    without = await _chunks("\n".join(lines), overlap=0)
    assert without[1].text.split("\n")[0] != without[0].text.split("\n")[-1]


@pytest.mark.asyncio
async def test_pages_are_a_boundary_unless_the_text_goes_on() -> None:
    chunks = await _chunks("First page text.", "Second page text.")
    assert [chunk.page_number for chunk in chunks] == [1, 2]
    chunks = await _chunks("Leave\n\nFirst page text.", "Rules\n\nSecond page text is longer.")
    assert [chunk.page_number for chunk in chunks] == [1, 2]
    (chunk,) = await _chunks("The fee has to be paid with-", "in 30 days after the invoice.")
    assert chunk.text == "The fee has to be paid within 30 days after the invoice."
    assert [region["page"] for region in chunk.source_regions or []] == [1, 2]
    (chunk,) = await _chunks("First part.", "Second part.", file_type="docx")
    assert chunk.text == "First part.\n\nSecond part."


@pytest.mark.asyncio
async def test_a_continued_paragraph_repeats_its_last_sentence() -> None:
    first = f"{SENTENCE} {SENTENCE} The fee has to be paid within"
    chunks = await _chunks(first, f"30 days. {SENTENCE} {SENTENCE}", size=48)
    assert any("paid within 30 days" in " ".join(c.text.split()) for c in chunks)


@pytest.mark.asyncio
async def test_text_without_sentences_is_cut_between_words() -> None:
    chunks = await _chunks("word " * 200 + "x" * 1200 + "end")
    assert "".join("".join(c.text.split()) for c in chunks) == "word" * 200 + "x" * 1200 + "end"
    chunks = await _chunks("x" * 1200)
    assert "".join(c.text for c in chunks) == "x" * 1200
    lines = "\n".join(f"value_{number} = compute({number})" for number in range(40))
    chunks = await _chunks(f"```\n{lines}\n```")
    assert all(line in lines or line == "```" for c in chunks for line in c.text.split("\n"))


@pytest.mark.asyncio
async def test_short_sections_share_a_chunk_with_the_common_path() -> None:
    text = "Manual\n\n1. On\nPress it.\n\n2. Off\nPress again."
    (chunk,) = await _chunks(text)
    assert chunk.section_path == "Manual"
    (chunk,) = await _chunks("1. On\nPress it.\n\n2. Off\nPress again.")
    assert chunk.section_path == "1. On"
    (chunk,) = await _chunks("Only text here.")
    assert chunk.section_path is None


@pytest.mark.asyncio
async def test_boxes_of_the_source_blocks_are_kept() -> None:
    boxes = [{"text": "Only text here.", "bbox": [0.1, 0.2, 0.5, 0.25]}]
    (chunk,) = await _chunks("Only text here.", blocks=boxes)
    assert chunk.source_regions == [
        {"page": 1, "start": 0, "end": 15, "boxes": [[0.1, 0.2, 0.5, 0.25]]}
    ]


@pytest.mark.asyncio
async def test_empty_document_and_wrong_sizes() -> None:
    assert await _chunks("", "\n \n") == []
    profile = ChunkingProfileConfig(
        strategy="structured", chunk_size_tokens=400, chunk_overlap_tokens=60
    )
    strategy = StructuredStrategy.from_profile(profile, "text-embedding-3-small", "v1")
    assert (strategy.chunk_size_tokens, strategy.chunk_overlap_tokens) == (400, 60)
    with pytest.raises(ValueError, match="smaller than"):
        StructuredStrategy(
            chunk_size_tokens=10, chunk_overlap_tokens=10, embedding_model="m", index_version="v1"
        )


@pytest.mark.asyncio
async def test_short_table_and_blocks_that_need_a_new_chunk() -> None:
    table = "| a | b |\n| 1 | 2 |"
    (chunk,) = await _chunks(f"Rates\n\nThe table:\n{table}")
    assert table in chunk.text
    # Two unrelated paragraphs: the second one moves whole, without overlap.
    paragraph = f"{SENTENCE} {SENTENCE}"
    chunks = await _chunks(f"{paragraph}\n\n{paragraph}")
    assert [chunk.text for chunk in chunks] == [paragraph, paragraph]
    # A long message leaves no room for the message before it.
    message = "10:15 Ben: " + "the pump is loud " * 11
    chunks = await _chunks(
        f"10:14 Ana: hello everybody, how are you all doing\n{message}\n{message}"
    )
    assert chunks[0].text.startswith("10:14") and not chunks[1].text.startswith("10:14")


@pytest.mark.asyncio
async def test_headings_that_do_not_fit() -> None:
    title = " ".join(["Hydraulik"] * 13)
    chunks = await _chunks(f"Short.\n# {title}\n## {title}\n{'wort ' * 90}", size=40)
    assert sum(chunk.text.count("wort") for chunk in chunks) == 90
    header = " | ".join(["Preis"] * 9)
    chunks = await _chunks(f"| {header} |\n| {'wort ' * 90}|", size=40)
    assert sum(chunk.text.count("wort") for chunk in chunks) == 90


def test_a_line_of_invisible_characters_is_no_block() -> None:
    assert _blocks("\u00ad" * 5) == []
