"""``DUPLICATE_OF`` relations from document metadata (R14-03).

Two sources, both explicit: ``documents.duplicate_of_document_id`` (set by upload and
connector duplicate detection), and an equal ``checksum`` inside the organization. Among
documents sharing a checksum the earliest upload is the original and every later one is
``DUPLICATE_OF`` it. The edge runs duplicate -> original. Documents on their way out are
ignored, and every other endpoint is read inside the organization.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, cap
from app.models.document import Document


class DuplicatesBuilder:
    name = "duplicates"
    relation_types = (DocumentRelationType.DUPLICATE_OF,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        org = str(document.organization_id)
        pairs = {
            *await self._explicit(session, document),
            *await self._by_checksum(session, document),
        }
        return cap(
            [
                DocumentRelation(
                    organization_id=org,
                    relation_type=DocumentRelationType.DUPLICATE_OF,
                    from_id=duplicate,
                    to_id=original,
                    source=RelationSource.METADATA,
                )
                for duplicate, original in sorted(pairs)
                if duplicate != original
            ]
        )

    async def _explicit(self, session: AsyncSession, document: Document) -> list[tuple[str, str]]:
        in_org = Document.organization_id == document.organization_id
        pairs: list[tuple[str, str]] = []
        if document.duplicate_of_document_id is not None:
            found = await session.execute(
                select(Document.id).where(
                    in_org,
                    Document.id == document.duplicate_of_document_id,
                    Document.status.not_in(INACTIVE_STATUSES),
                )
            )
            pairs.extend((str(document.id), str(original)) for original in found.scalars())
        copies = await session.execute(
            select(Document.id).where(
                in_org,
                Document.duplicate_of_document_id == document.id,
                Document.status.not_in(INACTIVE_STATUSES),
            )
        )
        pairs.extend((str(copy), str(document.id)) for copy in copies.scalars())
        return pairs

    async def _by_checksum(
        self, session: AsyncSession, document: Document
    ) -> list[tuple[str, str]]:
        if not document.checksum:
            return []
        rows = (
            await session.execute(
                select(Document.id, Document.created_at)
                .where(
                    Document.organization_id == document.organization_id,
                    Document.checksum == document.checksum,
                    Document.status.not_in(INACTIVE_STATUSES),
                )
                .order_by(Document.created_at, Document.id)
            )
        ).all()
        ids = [str(doc_id) for doc_id, _created in rows]
        if str(document.id) not in ids:
            return []
        original = ids[0]
        if original == str(document.id):
            return [(other, original) for other in ids[1:]]
        return [(str(document.id), original)]
