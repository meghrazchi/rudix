"""``PART_OF`` relations from connector items: the file on a ticket, the page below a page.

An item whose parent in the source is a document too (not a folder or a project) is part of
it. Read from ``external_items`` in both directions, inside one connection.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import and_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, max_relations
from app.models.connector import ExternalItem
from app.models.document import Document


class PartsBuilder:
    name = "parts"
    relation_types = (DocumentRelationType.PART_OF,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        if document.connector_external_item_id is None:
            return []
        part, whole = aliased(ExternalItem), aliased(ExternalItem)
        part_document, whole_document = aliased(Document), aliased(Document)
        org = document.organization_id
        rows = await session.execute(
            select(part_document.id, whole_document.id, part.item_type)
            .select_from(part)
            .join(
                whole,
                and_(
                    whole.connection_id == part.connection_id,
                    whole.organization_id == org,
                    whole.provider_item_id == part.provider_parent_id,
                    whole.id != part.id,
                ),
            )
            .join(part_document, part_document.connector_external_item_id == part.id)
            .join(whole_document, whole_document.connector_external_item_id == whole.id)
            .where(
                part.organization_id == org,
                or_(
                    part.id == document.connector_external_item_id,
                    whole.id == document.connector_external_item_id,
                ),
                part_document.organization_id == org,
                whole_document.organization_id == org,
                part_document.status.not_in(INACTIVE_STATUSES),
                whole_document.status.not_in(INACTIVE_STATUSES),
                part_document.id != whole_document.id,
            )
            .order_by(part_document.created_at.desc(), part_document.id)
            .limit(max_relations())
        )
        return [
            DocumentRelation(
                organization_id=str(org),
                relation_type=DocumentRelationType.PART_OF,
                from_id=str(part_id),
                to_id=str(whole_id),
                source=RelationSource.METADATA,
                properties={"match": item_type},
            )
            for part_id, whole_id, item_type in rows.all()
        ]
