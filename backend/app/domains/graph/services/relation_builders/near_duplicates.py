"""``NEAR_DUPLICATE_OF`` relations from shared chunk hashes (R14-03).

Two documents are near duplicates when the share of their distinct text chunk hashes that
both hold, relative to the larger document, reaches ``GRAPH_NEAR_DUPLICATE_THRESHOLD``.
Only chunks of the configured index version are compared, documents with fewer than
``GRAPH_NEAR_DUPLICATE_MIN_CHUNKS`` text chunks are skipped, and exact duplicates (same
checksum) are left to ``DUPLICATE_OF``. Hashes are compared inside the database, so no
chunk text and no hash list reaches the worker. The relation is symmetric and carries
``overlap`` and ``shared_chunks``.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import (
    INACTIVE_STATUSES,
    cap,
    max_relations,
)
from app.models.document import Document, DocumentChunk


def _text_hashes() -> list:
    return [
        DocumentChunk.chunk_type == "text",
        DocumentChunk.chunk_hash.is_not(None),
        DocumentChunk.index_version == settings.document_index_version,
    ]


class NearDuplicatesBuilder:
    name = "near_duplicates"
    relation_types = (DocumentRelationType.NEAR_DUPLICATE_OF,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        own_count = await self._distinct_hashes(session, document.id)
        if own_count < int(settings.graph_near_duplicate_min_chunks):
            return []
        mine = (
            select(DocumentChunk.chunk_hash)
            .where(DocumentChunk.document_id == document.id, *_text_hashes())
            .scalar_subquery()
        )
        shared_query = (
            select(
                DocumentChunk.document_id,
                Document.checksum,
                func.count(distinct(DocumentChunk.chunk_hash)).label("shared"),
            )
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.organization_id == document.organization_id,
                Document.id != document.id,
                Document.status.not_in(INACTIVE_STATUSES),
                DocumentChunk.chunk_hash.in_(mine),
                *_text_hashes(),
            )
            .group_by(DocumentChunk.document_id, Document.checksum)
            .order_by(func.count(distinct(DocumentChunk.chunk_hash)).desc())
            .limit(max_relations() * 2)
        )
        candidates = {
            doc_id: (checksum, int(shared))
            for doc_id, checksum, shared in (await session.execute(shared_query)).all()
        }
        if not candidates:
            return []
        totals = await self._totals(session, list(candidates))
        threshold = float(settings.graph_near_duplicate_threshold)
        org = str(document.organization_id)
        found: list[tuple[float, DocumentRelation]] = []
        for other_id, (checksum, shared) in candidates.items():
            other_total = totals.get(other_id, 0)
            if other_total < int(settings.graph_near_duplicate_min_chunks):
                continue
            if document.checksum and checksum == document.checksum:
                continue
            overlap = shared / max(own_count, other_total)
            if overlap < threshold:
                continue
            found.append(
                (
                    overlap,
                    DocumentRelation(
                        organization_id=org,
                        relation_type=DocumentRelationType.NEAR_DUPLICATE_OF,
                        from_id=str(document.id),
                        to_id=str(other_id),
                        source=RelationSource.METADATA,
                        properties={"overlap": round(overlap, 4), "shared_chunks": shared},
                    ),
                )
            )
        found.sort(key=lambda pair: pair[0], reverse=True)
        return cap([relation for _overlap, relation in found])

    @staticmethod
    async def _distinct_hashes(session: AsyncSession, document_id: UUID) -> int:
        count = await session.execute(
            select(func.count(distinct(DocumentChunk.chunk_hash))).where(
                DocumentChunk.document_id == document_id, *_text_hashes()
            )
        )
        return int(count.scalar_one() or 0)

    @staticmethod
    async def _totals(session: AsyncSession, document_ids: list[UUID]) -> dict[UUID, int]:
        rows = await session.execute(
            select(DocumentChunk.document_id, func.count(distinct(DocumentChunk.chunk_hash)))
            .where(DocumentChunk.document_id.in_(document_ids), *_text_hashes())
            .group_by(DocumentChunk.document_id)
        )
        return {doc_id: int(total) for doc_id, total in rows.all()}
