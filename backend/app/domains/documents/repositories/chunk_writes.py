"""Batched writes of a document's pages and chunks (ingestion throughput).

The chunk stage replaces every page and chunk row of a document at once. One ``INSERT`` with
many parameter sets per batch replaces a flush and a re-read per row; the stored rows are the
same as with ``DocumentRepository.create_document_page`` and ``create_document_chunk``.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import Table, bindparam, func, insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.documents.services.fts_config import fts_vector_expression
from app.models.document import DocumentChunk, DocumentPage

# Rows sent in one round trip; bounds the driver's buffer for documents with long chunks.
WRITE_BATCH_ROWS = 500
_FTS_TEXT = "fts_source_text"


def _batches(rows: Sequence[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(rows), WRITE_BATCH_ROWS):
        yield list(rows[start : start + WRITE_BATCH_ROWS])


async def insert_document_pages(
    session: AsyncSession, *, document_id: UUID, pages: Sequence[Any]
) -> None:
    """Insert ``pages`` (page_number, text, char_count); an existing page is replaced."""
    statement = pg_insert(cast(Table, DocumentPage.__table__))
    statement = statement.on_conflict_do_update(
        constraint="uq_document_pages_document_id",
        set_={
            "text": statement.excluded.text,
            "char_count": statement.excluded.char_count,
            "updated_at": func.now(),
        },
    )
    rows = [
        {
            "id": uuid4(),
            "document_id": document_id,
            "page_number": page.page_number,
            "text": page.text,
            "char_count": page.char_count,
        }
        for page in pages
    ]
    connection = await session.connection()
    for batch in _batches(rows):
        await connection.execute(statement, batch)


async def insert_document_chunks(session: AsyncSession, rows: Sequence[dict[str, Any]]) -> None:
    """Insert chunk rows (column values with ``id``).

    Every row has the same keys and the document's ``fts_config``. Rows without a parent go
    first, because each parameter set is checked against the parent foreign key on its own.
    """
    if not rows:
        return
    ordered = sorted(rows, key=lambda row: row.get("parent_chunk_id") is not None)
    connection = await session.connection()
    statement: Any = insert(cast(Table, DocumentChunk.__table__))
    config = rows[0].get("fts_config")
    if config is not None and connection.dialect.name == "postgresql":
        # R06-09: language-aware vector, written in the INSERT itself.
        statement = statement.values(fts_vector=fts_vector_expression(config, bindparam(_FTS_TEXT)))
        ordered = [{**row, _FTS_TEXT: row["text"]} for row in ordered]
    for batch in _batches(ordered):
        await connection.execute(statement, batch)
