"""PostgreSQL store of the relations between documents, for the relation sync.

Same contract as ``DocumentRelationRepository`` (Neo4j), bound to the session of the sync.
Only relations with a document at both ends are stored: collections, folders and topics are
rows of their own tables already. Each write runs in a savepoint, so a failed batch leaves
the session usable and the sync reports it as ``partial``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import delete, exists, func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.logging import get_logger
from app.db.upsert import insert_for
from app.domains.graph.repositories.document_relation_repository import StoredRelation
from app.domains.graph.schemas.document_relation_reads import DOCUMENT_TO_DOCUMENT_TYPES
from app.domains.graph.schemas.document_relations import DocumentRelationType
from app.models.document import Document
from app.models.document_relation import DocumentLinkKey
from app.models.document_relation import StoredDocumentRelation as Row

logger = get_logger("graph.repositories.stored_relations")


class StoredRelationRepository:
    types: tuple[DocumentRelationType, ...] = DOCUMENT_TO_DOCUMENT_TYPES

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    def is_available(self) -> bool:
        return True

    async def list_document_relations(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        relation_types: Sequence[DocumentRelationType],
    ) -> list[StoredRelation] | None:
        document = UUID(str(document_id))
        rows = await self._session.execute(
            select(Row).where(
                Row.organization_id == UUID(str(organization_id)),
                or_(Row.from_document_id == document, Row.to_document_id == document),
                Row.relation_type.in_([t.value for t in relation_types]),
            )
        )
        return [
            StoredRelation(
                relation_type=DocumentRelationType(row.relation_type),
                relation_id=str(row.id),
                source=row.source,
                confidence=row.confidence,
                properties=dict(row.properties_json or {}),
                other_document_id=str(
                    row.to_document_id if row.from_document_id == document else row.from_document_id
                ),
                starts_here=row.from_document_id == document,
            )
            for row in rows.scalars()
        ]

    async def get_relations(self, **_: Any) -> list[StoredRelation] | None:
        """Relations that do not touch the document (folders) are never stored here."""
        return []

    async def upsert_relations(
        self,
        *,
        organization_id: UUID | str,
        relation_type: DocumentRelationType,
        rows: Sequence[dict[str, Any]],
    ) -> int:
        organization = UUID(str(organization_id))
        now = datetime.now(UTC)
        values = [
            {
                "id": UUID(row["relation_id"]),
                "organization_id": organization,
                "relation_type": relation_type.value,
                "from_document_id": UUID(row["from_id"]),
                "to_document_id": UUID(row["to_id"]),
                "source": row["source"],
                "confidence": row["confidence"],
                "properties_json": {k: v for k, v in row["properties"].items() if v is not None},
                "created_at": now,
                "updated_at": now,
            }
            # One order for every writer: two syncs that share relations never deadlock.
            for row in sorted(rows, key=lambda row: str(row["relation_id"]))
        ]
        statement = insert_for(self._session, Row).values(values)
        new = statement.excluded
        return await self._write(
            statement.on_conflict_do_update(
                index_elements=[Row.id],
                set_={
                    "source": new.source,
                    "confidence": new.confidence,
                    "properties": new.properties,
                    "updated_at": new.updated_at,
                },
                where=Row.organization_id == organization,
            )
        )

    async def delete_relations(
        self,
        *,
        organization_id: UUID | str,
        relation_type: DocumentRelationType,
        relation_ids: Sequence[str],
    ) -> int:
        return await self._write(
            delete(Row)
            .where(
                Row.organization_id == UUID(str(organization_id)),
                Row.relation_type == relation_type.value,
                Row.id.in_([UUID(value) for value in relation_ids]),
            )
            .execution_options(synchronize_session=False)
        )

    async def _write(self, statement: Any) -> int:
        try:
            async with self._session.begin_nested():
                await self._session.execute(statement)
        except SQLAlchemyError as exc:
            logger.warning("graph.stored_relations.write_failed", error_type=type(exc).__name__)
            return 0
        return 1


async def related_document_ids(session: AsyncSession, document: Any) -> list[UUID]:
    """Documents at the other end of the document's relations (for a deletion)."""
    rows = await session.execute(
        select(Row.from_document_id, Row.to_document_id).where(
            Row.organization_id == document.organization_id,
            or_(Row.from_document_id == document.id, Row.to_document_id == document.id),
        )
    )
    return sorted({i for pair in rows.all() for i in pair} - {document.id}, key=str)


async def remove_document_relations(session: AsyncSession, document: Any) -> None:
    """Delete the relations and link keys of a document that is being deleted."""
    await session.execute(
        delete(Row).where(
            Row.organization_id == document.organization_id,
            or_(Row.from_document_id == document.id, Row.to_document_id == document.id),
        )
    )
    await session.execute(delete(DocumentLinkKey).where(DocumentLinkKey.document_id == document.id))


def without_link_keys() -> Any:
    """Condition on ``Document``: no relation sync has run for it yet."""
    return ~exists().where(DocumentLinkKey.document_id == Document.id)


async def stored_relation_counts(
    session: AsyncSession, organization_id: UUID
) -> tuple[dict[str, int], str | None]:
    """Relations per type and the last change, for the admin status."""
    rows = (
        await session.execute(
            select(Row.relation_type, func.count(), func.max(Row.updated_at))
            .where(Row.organization_id == organization_id)
            .group_by(Row.relation_type)
        )
    ).all()
    changed = [stamp for _type, _count, stamp in rows]
    return {t: int(n) for t, n, _stamp in rows}, max(changed).isoformat() if changed else None
