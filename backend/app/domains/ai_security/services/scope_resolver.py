"""Scope labels of documents, resolved in PostgreSQL (R19-01, D23).

A document's labels are the union of its collections' labels, its connector source's labels,
and the labels of matching metadata rules. The callers pass a bounded list of documents (an
activity event holds at most ``AI_SECURITY_EVENT_MAX_DOCUMENT_IDS``); inactive labels and
rows of other organizations never match.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Sequence
from uuid import UUID

from sqlalchemy import and_, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.collection import CollectionDocument
from app.models.connector import ExternalItem
from app.models.connector_source import SourceDocument
from app.models.data_scope import DataScopeAssignment, DataScopeLabel, DataScopeMetadataRule
from app.models.document import Document
from app.models.metadata import DocumentMetadata

# One statement binds at most this many document ids.
_CHUNK_SIZE = 500


async def _assigned_labels(
    session: AsyncSession, organization_id: UUID, document_ids: Sequence[UUID]
) -> list[tuple[UUID, UUID]]:
    active = and_(
        DataScopeAssignment.organization_id == organization_id,
        DataScopeLabel.id == DataScopeAssignment.label_id,
        DataScopeLabel.organization_id == organization_id,
        DataScopeLabel.is_active.is_(True),
    )
    # The joins to ``documents`` keep a foreign document id from resolving to anything.
    owned = and_(Document.organization_id == organization_id, Document.id.in_(document_ids))
    by_collection = (
        select(Document.id, DataScopeLabel.id)
        .join(CollectionDocument, CollectionDocument.document_id == Document.id)
        .join(
            DataScopeAssignment,
            DataScopeAssignment.collection_id == CollectionDocument.collection_id,
        )
        .join(DataScopeLabel, active)
        .where(owned)
    )
    by_item = (
        select(Document.id, DataScopeLabel.id)
        .join(ExternalItem, ExternalItem.id == Document.connector_external_item_id)
        .join(
            DataScopeAssignment,
            DataScopeAssignment.external_source_id == ExternalItem.external_source_id,
        )
        .join(DataScopeLabel, active)
        .where(owned, ExternalItem.organization_id == organization_id)
    )
    by_source_document = (
        select(Document.id, DataScopeLabel.id)
        .join(SourceDocument, SourceDocument.document_id == Document.id)
        .join(ExternalItem, ExternalItem.id == SourceDocument.external_item_id)
        .join(
            DataScopeAssignment,
            DataScopeAssignment.external_source_id == ExternalItem.external_source_id,
        )
        .join(DataScopeLabel, active)
        .where(owned, SourceDocument.organization_id == organization_id)
    )
    rows = await session.execute(union_all(by_collection, by_item, by_source_document))
    return [(document_id, label_id) for document_id, label_id in rows.all()]


def _metadata_values(value_text: str | None, value_json: list | None) -> set[str]:
    values = {value_text} if value_text else set()
    if isinstance(value_json, list):
        values.update(item for item in value_json if isinstance(item, str))
    return values


async def _metadata_labels(
    session: AsyncSession, organization_id: UUID, document_ids: Sequence[UUID]
) -> list[tuple[UUID, UUID]]:
    ruled_fields = select(DataScopeMetadataRule.field_id).where(
        DataScopeMetadataRule.organization_id == organization_id
    )
    rows = await session.execute(
        select(
            DocumentMetadata.document_id,
            DocumentMetadata.field_id,
            DocumentMetadata.value_text,
            DocumentMetadata.value_json,
        ).where(
            DocumentMetadata.organization_id == organization_id,
            DocumentMetadata.document_id.in_(document_ids),
            DocumentMetadata.field_id.in_(ruled_fields),
        )
    )
    documents: dict[tuple[UUID, str], set[UUID]] = defaultdict(set)
    by_field: dict[UUID, set[str]] = defaultdict(set)
    for document_id, field_id, value_text, value_json in rows.all():
        for value in _metadata_values(value_text, value_json):
            documents[(field_id, value)].add(document_id)
            by_field[field_id].add(value)
    if not by_field:
        return []
    matches = await session.execute(
        select(
            DataScopeMetadataRule.field_id,
            DataScopeMetadataRule.match_value,
            DataScopeMetadataRule.label_id,
        )
        .join(DataScopeLabel, DataScopeLabel.id == DataScopeMetadataRule.label_id)
        .where(
            DataScopeMetadataRule.organization_id == organization_id,
            DataScopeLabel.organization_id == organization_id,
            DataScopeLabel.is_active.is_(True),
            or_(
                *(
                    and_(
                        DataScopeMetadataRule.field_id == field_id,
                        DataScopeMetadataRule.match_value.in_(values),
                    )
                    for field_id, values in by_field.items()
                )
            ),
        )
    )
    return [
        (document_id, label_id)
        for field_id, match_value, label_id in matches.all()
        for document_id in documents[(field_id, match_value)]
    ]


async def resolve_document_labels(
    session: AsyncSession, *, organization_id: UUID, document_ids: Iterable[UUID]
) -> dict[UUID, frozenset[UUID]]:
    """``{document_id: label ids}`` for the documents that carry at least one label."""
    ids = sorted(set(document_ids))
    labels: dict[UUID, set[UUID]] = defaultdict(set)
    for start in range(0, len(ids), _CHUNK_SIZE):
        chunk = ids[start : start + _CHUNK_SIZE]
        for document_id, label_id in (
            *await _assigned_labels(session, organization_id, chunk),
            *await _metadata_labels(session, organization_id, chunk),
        ):
            labels[document_id].add(label_id)
    return {document_id: frozenset(items) for document_id, items in labels.items()}
