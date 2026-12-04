"""``HAS_TOPIC`` relations from taxonomy values (R14-03).

Select and multi-select values of active metadata fields (F256) become topics. A topic is
identified by organization, field name and value (case-insensitive); the relation carries
``field_key`` and ``value`` so a reader does not need a Postgres lookup.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.graph.schemas.document_relations import (
    MAX_PROPERTY_STRING_LENGTH,
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import cap, topic_id
from app.models.document import Document
from app.models.metadata import DocumentMetadata, MetadataField

TOPIC_FIELD_TYPES = ("select", "multi_select")


def _values(value_text: str | None, value_json: list | None) -> list[str]:
    raw: list[object] = list(value_json) if isinstance(value_json, list) else [value_text]
    seen: dict[str, str] = {}
    for item in raw:
        if isinstance(item, str) and item.strip():
            seen.setdefault(item.strip().casefold(), item.strip()[:MAX_PROPERTY_STRING_LENGTH])
    return list(seen.values())


class TopicsBuilder:
    name = "topics"
    relation_types = (DocumentRelationType.HAS_TOPIC,)

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        org = str(document.organization_id)
        rows = (
            await session.execute(
                select(MetadataField.name, DocumentMetadata.value_text, DocumentMetadata.value_json)
                .join(DocumentMetadata, DocumentMetadata.field_id == MetadataField.id)
                .where(
                    DocumentMetadata.document_id == document.id,
                    DocumentMetadata.organization_id == document.organization_id,
                    MetadataField.organization_id == document.organization_id,
                    MetadataField.is_active.is_(True),
                    MetadataField.field_type.in_(TOPIC_FIELD_TYPES),
                )
                .order_by(MetadataField.name)
            )
        ).all()
        relations: dict[str, DocumentRelation] = {}
        for field_key, value_text, value_json in rows:
            for value in _values(value_text, value_json):
                relation = DocumentRelation(
                    organization_id=org,
                    relation_type=DocumentRelationType.HAS_TOPIC,
                    from_id=str(document.id),
                    to_id=topic_id(org, field_key, value),
                    source=RelationSource.METADATA,
                    properties={
                        "field_key": field_key[:MAX_PROPERTY_STRING_LENGTH],
                        "value": value,
                    },
                )
                relations.setdefault(relation.relation_id, relation)
        return cap(list(relations.values()))
