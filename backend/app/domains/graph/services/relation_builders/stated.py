"""Relations a document states in its own words: it replaces or amends another one.

The references builder stores what a sentence says about the document it names
(``document_references.intent``). The rows of both sides are read here, so a sync of either
document returns the same relation. ``AMENDS`` runs from the amendment to the document it
changes: an answer about a contract needs both.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.domains.documents.extraction.reference_intent import AMENDS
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
from app.models.connector import ExternalItem
from app.models.document import Document
from app.models.document_reference import DocumentReference, ReferenceStatus

_Owner = tuple[UUID | None, UUID | None]


def same_owner(first: _Owner, second: _Owner) -> bool:
    """Both came through one connection, or neither did and one person uploaded both."""
    if first[1] is not None or second[1] is not None:
        return first[1] == second[1]
    return first[0] is not None and first[0] == second[0]


async def stated_relations(
    session: AsyncSession,
    document: Document,
    intents: Mapping[str, bool],
    relation_type: DocumentRelationType,
) -> list[DocumentRelation]:
    """Relations from the stored intents; ``True`` turns the direction round."""
    source, target = aliased(Document), aliased(Document)
    source_item, target_item = aliased(ExternalItem), aliased(ExternalItem)
    rows = await session.execute(
        select(
            DocumentReference,
            source.uploaded_by_user_id,
            source_item.connection_id,
            target.uploaded_by_user_id,
            target_item.connection_id,
        )
        .join(source, source.id == DocumentReference.source_document_id)
        .join(target, target.id == DocumentReference.target_document_id)
        .outerjoin(source_item, source_item.id == source.connector_external_item_id)
        .outerjoin(target_item, target_item.id == target.connector_external_item_id)
        .where(
            DocumentReference.organization_id == document.organization_id,
            DocumentReference.intent.in_(list(intents)),
            DocumentReference.status.in_(
                [ReferenceStatus.resolved.value, ReferenceStatus.approved.value]
            ),
            or_(
                DocumentReference.source_document_id == document.id,
                DocumentReference.target_document_id == document.id,
            ),
            source.organization_id == document.organization_id,
            target.organization_id == document.organization_id,
            source.status.not_in(INACTIVE_STATUSES),
            target.status.not_in(INACTIVE_STATUSES),
        )
        .order_by(DocumentReference.confidence.desc(), DocumentReference.id)
        .limit(max_relations())
    )
    relations: list[DocumentRelation] = []
    for row, source_owner, source_connection, target_owner, target_connection in rows.all():
        start, end = row.source_document_id, row.target_document_id
        if intents[row.intent]:
            start, end = end, start
        properties: dict[str, Any] = {"match": row.match_kind}
        if row.anchor:
            properties["anchor"] = row.anchor
        if row.page_number is not None:
            properties["page_number"] = row.page_number
        if same_owner((source_owner, source_connection), (target_owner, target_connection)):
            properties["same_owner"] = True
        relations.append(
            DocumentRelation(
                organization_id=str(document.organization_id),
                relation_type=relation_type,
                from_id=str(start),
                to_id=str(end),
                source=RelationSource.TEXT,
                confidence=row.confidence,
                properties=properties,
            )
        )
    return relations


class AmendmentsBuilder:
    name = "amendments"
    relation_types = (DocumentRelationType.AMENDS,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        return cap(
            await stated_relations(session, document, {AMENDS: False}, DocumentRelationType.AMENDS)
        )
