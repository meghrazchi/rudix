"""``IN_FOLDER`` and ``CHILD_OF`` relations from connector item parents (R14-03).

A connector document sits in the folder its external item names as ``provider_parent_id``.
The folder id is derived from organization, connection and that provider id, so a folder
needs no row of its own. ``CHILD_OF`` follows the parent chain upwards through the
connection's external items (at most ``MAX_FOLDER_DEPTH`` levels, cycles stop the walk).
Uploads have no folder. ``CHILD_OF`` does not touch the document, so a sync only writes it
when missing or changed and never deletes it (see ``GraphRelationService``).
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
from app.domains.graph.services.relation_builders._common import cap, folder_id
from app.models.connector import ExternalItem
from app.models.document import Document

MAX_FOLDER_DEPTH = 20


class FoldersBuilder:
    name = "folders"
    relation_types = (DocumentRelationType.IN_FOLDER, DocumentRelationType.CHILD_OF)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        if document.connector_external_item_id is None:
            return []
        item = (
            await session.execute(
                select(ExternalItem.connection_id, ExternalItem.provider_parent_id).where(
                    ExternalItem.id == document.connector_external_item_id,
                    ExternalItem.organization_id == document.organization_id,
                )
            )
        ).first()
        if item is None or not item.provider_parent_id:
            return []
        org, connection = str(document.organization_id), str(item.connection_id)
        current = item.provider_parent_id
        relations = [
            DocumentRelation(
                organization_id=org,
                relation_type=DocumentRelationType.IN_FOLDER,
                from_id=str(document.id),
                to_id=folder_id(org, connection, current),
                source=RelationSource.METADATA,
            )
        ]
        seen = {current}
        for _ in range(MAX_FOLDER_DEPTH):
            parent = (
                await session.execute(
                    select(ExternalItem.provider_parent_id).where(
                        ExternalItem.organization_id == document.organization_id,
                        ExternalItem.connection_id == item.connection_id,
                        ExternalItem.provider_item_id == current,
                    )
                )
            ).scalar_one_or_none()
            if not parent or parent in seen:
                break
            relations.append(
                DocumentRelation(
                    organization_id=org,
                    relation_type=DocumentRelationType.CHILD_OF,
                    from_id=folder_id(org, connection, current),
                    to_id=folder_id(org, connection, parent),
                    source=RelationSource.METADATA,
                )
            )
            seen.add(parent)
            current = parent
        return cap(relations)
