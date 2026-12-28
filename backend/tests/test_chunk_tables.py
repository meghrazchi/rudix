"""Table chunks: typed text chunks, separate chunks for tables no text chunk covers."""

from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

from app.domains.documents.chunking.protocol import ChunkPayload
from app.domains.documents.extraction.models import TableBlock, TableCell
from app.domains.documents.services.table_chunking_service import build_table_chunks
from app.domains.documents.services.text_extraction import ExtractedSection
from app.domains.documents.services.text_normalization import clean_extracted_sections
from app.workers.ingestion.pages import carried_fields, page_record, to_chunk_pages, to_sections
from app.workers.ingestion.stages import chunk_tables
from app.workers.ingestion.stages.chunk_tables import match_tables, table_rows


def _table(rows: list[tuple[str, ...]], *, index: int = 0, page: int = 1) -> TableBlock:
    return TableBlock(
        page_number=page,
        table_index=index,
        row_count=len(rows),
        col_count=2,
        cells=tuple(TableCell(0, 0, "x") for _ in rows),
        markdown="",
        json_data=tuple(rows),
        caption="Prices",
        confidence=0.9,
        extraction_engine="test",
        bbox=None,
    )


def _chunk(index: int, text: str, *, kind: str = "table", page: int | None = 1) -> ChunkPayload:
    regions = None if page is None else [{"page": page, "start": 0, "end": 1, "boxes": []}]
    return ChunkPayload(
        document_id=uuid4(),
        page_number=page,
        chunk_index=index,
        text=text,
        token_count=1,
        embedding_model="m",
        index_version="v1",
        block_type=kind,
        source_regions=regions,
    )


HEADER = ("Part", "Price")


def test_covered_tables_are_not_indexed_twice() -> None:
    table = _table([HEADER, ("Pump", "5"), ("Valve", "7")])
    chunks = [
        _chunk(0, "| Part | Price |\n| Pump | 5 |"),
        _chunk(1, "| Part | Price |\n| Valve | 7 |"),
        _chunk(2, "Pump 5", kind="paragraph"),
    ]
    metadata, separate = match_tables(chunks, [(table, "Offers")])
    assert separate == []
    assert sorted(metadata) == [0, 1]
    assert metadata[0]["headers"] == ["Part", "Price"]
    assert metadata[0]["section_context"] == "Offers"


def test_uncovered_tables_get_chunks_of_their_own() -> None:
    half = _table([HEADER, ("Pump", "5"), ("Valve", "7")])
    other_page = _table([HEADER, ("Hose", "9")], index=1, page=2)
    empty = _table([], index=2)
    chunks = [_chunk(0, "| Part | Price |\n| Pump | 5 |"), _chunk(1, "text", page=None)]
    metadata, separate = match_tables(chunks, [(half, None), (other_page, None), (empty, None)])
    assert list(metadata) == [0]
    assert [table.table_index for table, _ in separate] == [0, 1, 2]
    assert match_tables(chunks, []) == ({}, [])


def test_a_chunk_belongs_to_the_table_with_the_most_rows() -> None:
    first = _table([HEADER, ("Pump", "5")])
    second = _table([HEADER, ("Hose", "9"), ("Seal", "1")], index=1)
    chunks = [_chunk(0, "| Part | Price |\n| Hose | 9 |\n| Seal | 1 |")]
    metadata, separate = match_tables(chunks, [(first, None), (second, None)])
    assert metadata[0]["table_index"] == 1
    assert [table.table_index for table, _ in separate] == [0]


def _words(text: str) -> int:
    return len(text.split())


def test_long_table_is_split_by_rows_with_its_header() -> None:
    rows = [(f"Part-{number}", f"{number} EUR") for number in range(20)]
    parts = build_table_chunks(_table([HEADER, *rows]), max_tokens=50, count_tokens=_words)
    assert len(parts) > 2
    assert all("| Part | Price |" in part.text and "Prices" in part.text for part in parts)
    assert all(_words(part.text) <= 50 for part in parts)
    assert parts[1].table_metadata["part"] == 2
    assert parts[1].table_metadata["parts"] == len(parts)
    assert "".join(part.text for part in parts).count("Part-") == 20


def test_short_or_tiny_table_stays_whole() -> None:
    table = _table([HEADER, ("Pump", "5")])
    for limit in (1000, 1):
        (whole,) = build_table_chunks(table, max_tokens=limit, count_tokens=_words)
        assert "part" not in whole.table_metadata


def test_rows_of_separate_tables() -> None:
    service = SimpleNamespace(build_point_id=lambda **values: f"p-{values['chunk_index']}")
    ctx: Any = SimpleNamespace(document_id=uuid4(), deps=SimpleNamespace(qdrant_service=service))
    tables = [(_table([HEADER, ("Pump", "5")]), None), (_table([HEADER, ("Hose", "9")]), "Offers")]
    rows = table_rows(ctx, tables, base_index=3, index_version="v1", max_tokens=400)
    assert [row["chunk_index"] for row in rows] == [3, 4]
    assert rows[0]["qdrant_point_id"] == "p-3" and rows[0]["chunk_type"] == "table"
    assert "Section: Offers" in rows[1]["text"]


def test_pages_carry_their_blocks_into_chunking() -> None:
    block = {"text": "a", "bbox": [0, 0, 1, 1]}
    page = {"page_number": 1, "text": "a", "char_count": 1, "blocks": [block]}
    assert to_chunk_pages([page])[0].blocks == (block,)
    assert carried_fields(page) == {"blocks": [block]}
    assert carried_fields({"page_number": 1}) == {}


def test_a_heading_level_reaches_chunking() -> None:
    record = page_record(ExtractedSection(1, "Costs", 5, heading_level=2))
    (section,), _ = clean_extracted_sections(to_sections([record]))
    cleaned = page_record(section, **carried_fields(record))
    assert to_chunk_pages([cleaned])[0].heading_level == 2
    assert "heading_level" not in page_record(ExtractedSection(1, "Costs", 5))


def test_blocks_that_do_not_fit_are_left_out(monkeypatch: Any) -> None:
    from app.workers.ingestion import pages

    monkeypatch.setattr(pages.settings, "ingest_artifact_max_part_bytes", 10)
    assert carried_fields({"blocks": [{"text": "a" * 50, "bbox": [0, 0, 1, 1]}]}) == {}


def test_a_table_without_text_is_skipped(monkeypatch: Any) -> None:
    empty = SimpleNamespace(text=" ", table_metadata={})
    monkeypatch.setattr(chunk_tables, "build_table_chunks", lambda *_a, **_k: [empty])
    ctx: Any = SimpleNamespace(document_id=uuid4())
    tables = [(_table([HEADER]), None)]
    assert table_rows(ctx, tables, base_index=0, index_version="v1", max_tokens=9) == []


def test_a_table_without_rows_is_only_its_caption() -> None:
    table = replace(_table([HEADER, ("Pump", "5")]), json_data=())
    (whole,) = build_table_chunks(table, max_tokens=50, count_tokens=_words)
    assert whole.text == "[Table 1 on page 1]: Prices"
