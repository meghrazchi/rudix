"""Chunk reads for the agent navigation tools (R13-02).

Every query joins ``documents`` and filters on the organization, so a chunk ID from another
organization reads exactly like a missing one. The outline query loads no chunk text.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document, DocumentChunk


@dataclass(frozen=True)
class ChunkOutlineRow:
    """One chunk's position in its document, without its text."""

    chunk_id: UUID
    chunk_index: int
    page_number: int | None
    section_path: str | None


class ChunkReadRepository:
    async def get_chunks_with_documents(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        chunk_ids: Sequence[UUID],
        index_versions: Sequence[str],
    ) -> list[tuple[DocumentChunk, Document]]:
        """The organization's chunks among ``chunk_ids`` in the given index versions, each
        with its document, in the order of ``chunk_ids``."""
        if not chunk_ids or not index_versions:
            return []
        statement = (
            select(DocumentChunk, Document)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.id.in_(list(chunk_ids)),
                DocumentChunk.index_version.in_(list(index_versions)),
                Document.organization_id == organization_id,
            )
        )
        rows = (await session.execute(statement)).all()
        by_id = {chunk.id: (chunk, document) for chunk, document in rows}
        return [by_id[chunk_id] for chunk_id in chunk_ids if chunk_id in by_id]

    async def list_outline_rows(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        document_id: UUID,
        index_version: str,
    ) -> list[ChunkOutlineRow]:
        """The positions of one document's chunks in ``index_version``, in chunk order."""
        statement = (
            select(
                DocumentChunk.id,
                DocumentChunk.chunk_index,
                DocumentChunk.page_number,
                DocumentChunk.section_path,
            )
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.document_id == document_id,
                DocumentChunk.index_version == index_version,
                Document.organization_id == organization_id,
            )
            .order_by(DocumentChunk.chunk_index.asc())
        )
        rows = (await session.execute(statement)).all()
        return [
            ChunkOutlineRow(
                chunk_id=row[0],
                chunk_index=int(row[1]),
                page_number=row[2],
                section_path=row[3],
            )
            for row in rows
        ]
