"""Table chunks of the chunk stage (F298): typed text chunks and separate table rows.

The page text holds every extracted table as rows. The ``structured`` strategy already cuts
those rows into chunks with a repeated header, so its table chunks get the table's metadata
and the table is not indexed a second time. Tables no chunk covers, and every table with the
other strategies, become chunks of their own; a long table is split by rows.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.core.config import settings
from app.core.settings.ai_providers import default_embedding_model_name
from app.domains.documents.chunking.hashing import compute_chunk_hash
from app.domains.documents.chunking.protocol import ChunkPayload
from app.domains.documents.chunking.strategies._base import encode_text, resolve_encoding
from app.domains.documents.extraction.models import TableBlock
from app.domains.documents.services.table_chunking_service import (
    build_table_chunk,
    build_table_chunks,
)
from app.workers.ingestion.context import StageContext
from app.workers.ingestion.pages import read_pages, table_from_dict
from app.workers.ingestion.stages.base import StageName

# (table, section context) of one page table.
PageTable = tuple[TableBlock, str | None]


async def read_tables(ctx: StageContext) -> list[PageTable]:
    """The table blocks the extract stage stored, in document order."""
    extract = ctx.metrics.get(StageName.extract, {})
    if not (
        settings.feature_enable_table_aware_retrieval
        and extract.get("advanced_extraction")
        and int(extract.get("total_table_blocks", 0)) > 0
    ):
        return []
    return [
        (table_from_dict(data), page.get("table_context"))
        for page in await read_pages(ctx, StageName.extract)
        for data in page.get("tables") or []
    ]


def _compact(text: str) -> str:
    return "".join(char for char in text if char.isalnum())


def _rows(table: TableBlock) -> list[str]:
    return [row for cells in table.json_data if (row := _compact("".join(cells)))]


def match_tables(
    chunks: Sequence[ChunkPayload], tables: Sequence[PageTable]
) -> tuple[dict[int, dict[str, Any]], list[PageTable]]:
    """Table metadata by chunk index, and the tables that need chunks of their own.

    A chunk belongs to the table of its pages that shares the most rows with it. A table is
    covered when the chunks hold every row of it.
    """
    if not tables:
        return {}, []
    metadata: dict[int, dict[str, Any]] = {}
    row_sets = [_rows(table) for table, _context in tables]
    seen: list[set[str]] = [set() for _ in tables]
    for chunk in chunks:
        if chunk.source_regions is None:
            continue
        pages = {region["page"] for region in chunk.source_regions}
        text = _compact(chunk.text)
        best = (0, -1)
        for number, (table, _context) in enumerate(tables):
            if table.page_number not in pages:
                continue
            found = {row for row in row_sets[number] if row in text}
            seen[number] |= found
            best = max(best, (len(found), number))
        if chunk.block_type == "table" and best[0]:
            table, context = tables[best[1]]
            metadata[chunk.chunk_index] = build_table_chunk(
                table, section_context=context
            ).table_metadata
    uncovered = [
        item
        for number, item in enumerate(tables)
        if not row_sets[number] or seen[number] < set(row_sets[number])
    ]
    return metadata, uncovered


def table_rows(
    ctx: StageContext,
    tables: Sequence[PageTable],
    *,
    base_index: int,
    index_version: str,
    max_tokens: int,
) -> list[dict[str, Any]]:
    """Chunk row values of tables that are indexed on their own."""
    model = default_embedding_model_name(settings)
    encoding = resolve_encoding(model)

    def count(text: str) -> int:
        return len(encode_text(encoding, text))

    rows: list[dict[str, Any]] = []
    for table, context in tables:
        for result in build_table_chunks(
            table, section_context=context, max_tokens=max_tokens, count_tokens=count
        ):
            if not result.text.strip():
                continue
            chunk_index = base_index + len(rows)
            rows.append(
                {
                    "document_id": ctx.document_id,
                    "page_number": table.page_number,
                    "chunk_index": chunk_index,
                    "text": result.text,
                    "token_count": count(result.text),
                    "qdrant_point_id": ctx.deps.qdrant_service.build_point_id(
                        document_id=ctx.document_id,
                        chunk_index=chunk_index,
                        index_version=index_version,
                    ),
                    "embedding_model": model,
                    "index_version": index_version,
                    "chunk_hash": compute_chunk_hash(result.text),
                    "section_path": f"page:{table.page_number}:table:{table.table_index}",
                    "chunk_type": "table",
                    "table_metadata": result.table_metadata,
                }
            )
    return rows
