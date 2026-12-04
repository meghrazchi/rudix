"""``SUPERSEDES`` and ``VERSION_OF`` relations from document metadata (R14-03).

``SUPERSEDES`` is explicit data: ``documents.superseded_by_document_id`` points from the
old document to its replacement, so the edge runs replacement -> old document.

``VERSION_OF`` links a document to the document it most likely replaced: the previous
upload in the same organization with the same file name (case-insensitive) and different
content. ``document_versions`` rows belong to a single document, so there is no explicit
cross-document lineage to read; this is the closest signal Postgres holds and it is
recorded with a lower confidence (0.7) than explicit relations. Exact duplicates (same
checksum, or marked ``duplicate_of_document_id``) are never versions of each other.
Only the immediate predecessor and successor are returned, so a chain stays a chain.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, cap
from app.models.document import Document

FILENAME_VERSION_CONFIDENCE = 0.7


class VersionsBuilder:
    name = "versions"
    relation_types = (DocumentRelationType.VERSION_OF, DocumentRelationType.SUPERSEDES)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        org = str(document.organization_id)
        rows = [
            *await self._supersedes(session, document, org),
            *await self._versions(session, document, org),
        ]
        return cap(rows)

    async def _supersedes(
        self, session: AsyncSession, document: Document, org: str
    ) -> list[DocumentRelation]:
        """Pairs ``(newer, older)``; the other document must belong to the organization."""
        pairs: list[tuple[str, str]] = []
        in_org = Document.organization_id == document.organization_id
        active = Document.status.not_in(INACTIVE_STATUSES)
        if document.superseded_by_document_id is not None:
            found = await session.execute(
                select(Document.id).where(
                    in_org, active, Document.id == document.superseded_by_document_id
                )
            )
            pairs.extend((str(newer), str(document.id)) for newer in found.scalars())
        replaced = await session.execute(
            select(Document.id).where(
                in_org, active, Document.superseded_by_document_id == document.id
            )
        )
        pairs.extend((str(document.id), str(older)) for older in replaced.scalars())
        return [
            DocumentRelation(
                organization_id=org,
                relation_type=DocumentRelationType.SUPERSEDES,
                from_id=newer,
                to_id=older,
                source=RelationSource.METADATA,
            )
            for newer, older in pairs
            if newer != older
        ]

    async def _versions(
        self, session: AsyncSession, document: Document, org: str
    ) -> list[DocumentRelation]:
        if document.duplicate_of_document_id is not None or not document.filename:
            return []
        same_name = and_(
            Document.organization_id == document.organization_id,
            Document.id != document.id,
            func.lower(Document.filename) == document.filename.lower(),
            Document.status.not_in(INACTIVE_STATUSES),
            Document.duplicate_of_document_id.is_(None),
        )
        if document.checksum:
            same_name = and_(
                same_name, or_(Document.checksum.is_(None), Document.checksum != document.checksum)
            )
        older_than_me = or_(
            Document.created_at < document.created_at,
            and_(Document.created_at == document.created_at, Document.id < document.id),
        )
        newer_than_me = or_(
            Document.created_at > document.created_at,
            and_(Document.created_at == document.created_at, Document.id > document.id),
        )
        predecessor = (
            await session.execute(
                select(Document.id)
                .where(same_name, older_than_me)
                .order_by(Document.created_at.desc(), Document.id.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        successor = (
            await session.execute(
                select(Document.id)
                .where(same_name, newer_than_me)
                .order_by(Document.created_at, Document.id)
                .limit(1)
            )
        ).scalar_one_or_none()
        pairs = []
        if predecessor is not None:
            pairs.append((document.id, predecessor))
        if successor is not None:
            pairs.append((successor, document.id))
        return [
            DocumentRelation(
                organization_id=org,
                relation_type=DocumentRelationType.VERSION_OF,
                from_id=str(newer),
                to_id=str(older),
                source=RelationSource.METADATA,
                confidence=FILENAME_VERSION_CONFIDENCE,
            )
            for newer, older in pairs
        ]
