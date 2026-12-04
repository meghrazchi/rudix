"""``IN_COLLECTION`` relations from collection membership (R14-03)."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import cap
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document


class CollectionsBuilder:
    name = "collections"
    relation_types = (DocumentRelationType.IN_COLLECTION,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        # The collection must belong to the document's organization: a membership row that
        # crosses organizations never becomes an edge.
        ids = (
            (
                await session.execute(
                    select(Collection.id)
                    .join(CollectionDocument, CollectionDocument.collection_id == Collection.id)
                    .where(
                        CollectionDocument.document_id == document.id,
                        Collection.organization_id == document.organization_id,
                        Collection.is_archived.is_(False),
                    )
                    .order_by(Collection.id)
                )
            )
            .scalars()
            .all()
        )
        org = str(document.organization_id)
        return cap(
            [
                DocumentRelation(
                    organization_id=org,
                    relation_type=DocumentRelationType.IN_COLLECTION,
                    from_id=str(document.id),
                    to_id=str(collection_id),
                    source=RelationSource.METADATA,
                )
                for collection_id in ids
            ]
        )
