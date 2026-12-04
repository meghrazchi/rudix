"""``SHARES_ENTITY`` relations from shared entity evidence (R14-06).

Documents whose chunks are evidence for at least ``GRAPH_SHARES_ENTITY_MIN_ENTITIES`` of the
same entities, strongest first, capped at ``GRAPH_SHARES_ENTITY_MAX_PER_DOCUMENT``. Past the cap, a
document stays only when this document is inside its own cap (symmetric edge set). The
relation is symmetric and carries ``entity_count`` and ``top_entity_ids`` (identifiers, no
names). The graph read is organization-anchored, and the other document is confirmed in
Postgres inside the organization. A failed graph read raises, so the sync keeps the
existing edges instead of deleting them.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.graph.repositories.document_entity_overlap_repository import (
    DocumentEntityOverlapRepository,
    SharedEntities,
)
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES
from app.models.document import Document


class SharesEntityBuilder:
    name = "shares_entity"
    relation_types = (DocumentRelationType.SHARES_ENTITY,)

    def __init__(self, overlap: DocumentEntityOverlapRepository | None = None) -> None:
        self._overlap = overlap or DocumentEntityOverlapRepository()

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        cap = int(settings.graph_shares_entity_max_per_document)
        found = await self._overlap.shared_entities(
            organization_id=document.organization_id,
            document_id=document.id,
            min_entities=int(settings.graph_shares_entity_min_entities),
            top_entities=int(settings.graph_shares_entity_top_entities),
            limit=cap * 2,
        )
        if found is None:
            raise RuntimeError("graph read failed")
        ids: dict[UUID, int] = {}
        for index, item in enumerate(found):
            try:
                ids[UUID(item.document_id)] = index
            except ValueError:
                continue
        if not ids:
            return []
        rows = await session.execute(
            select(Document.id).where(
                Document.id.in_(list(ids)),
                Document.organization_id == document.organization_id,
                Document.status.not_in(INACTIVE_STATUSES),
            )
        )
        active = set(rows.scalars().all())
        org = str(document.organization_id)
        valid: list[tuple[UUID, SharedEntities]] = []
        for item in found:
            try:
                other = UUID(item.document_id)
            except ValueError:
                continue
            if other in active and other != document.id:
                valid.append((other, item))
        kept = valid[:cap] + await self._mutual(document, valid[cap:], cap)
        relations: list[DocumentRelation] = []
        for other, item in kept:
            relations.append(
                DocumentRelation(
                    organization_id=org,
                    relation_type=DocumentRelationType.SHARES_ENTITY,
                    from_id=str(document.id),
                    to_id=str(other),
                    source=RelationSource.METADATA,
                    properties={
                        "entity_count": item.entity_count,
                        "top_entity_ids": item.top_entity_ids,
                    },
                )
            )
        return relations

    async def _mutual(
        self, document: Document, rest: list[tuple[UUID, SharedEntities]], cap: int
    ) -> list[tuple[UUID, SharedEntities]]:
        """Candidates past the cap whose own top ``cap`` holds the document.

        The relation is symmetric and diffed per document, so a one-sided cap would make
        each side delete the edge the other writes.
        """
        kept: list[tuple[UUID, SharedEntities]] = []
        for other, item in rest:
            theirs = await self._overlap.shared_entities(
                organization_id=document.organization_id,
                document_id=other,
                min_entities=int(settings.graph_shares_entity_min_entities),
                top_entities=int(settings.graph_shares_entity_top_entities),
                limit=cap,
            )
            if theirs is None:
                raise RuntimeError("graph read failed")
            if any(hit.document_id == str(document.id) for hit in theirs):
                kept.append((other, item))
        return kept
