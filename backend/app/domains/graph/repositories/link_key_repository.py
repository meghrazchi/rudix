"""Rows of ``document_link_keys``: names and mentions of documents, by organization."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.upsert import insert_for
from app.domains.graph.services.link_keys import LinkKey, SourceItem
from app.models.connector import ExternalItem
from app.models.document import Document, DocumentChunk
from app.models.document_relation import DocumentLinkKey, LinkKind, LinkRole

_HASHES_PER_QUERY = 500


class LinkKeyRepository:
    async def source_item(self, session: AsyncSession, document: Document) -> SourceItem | None:
        """The connector item of a document, inside the document's organization."""
        if document.connector_external_item_id is None:
            return None
        row = (
            await session.execute(
                select(
                    ExternalItem.title, ExternalItem.source_url, ExternalItem.metadata_json
                ).where(
                    ExternalItem.id == document.connector_external_item_id,
                    ExternalItem.organization_id == document.organization_id,
                )
            )
        ).first()
        if row is None:
            return None
        return SourceItem(row.title or "", row.source_url or "", row.metadata_json or {})

    async def replace(
        self, session: AsyncSession, document: Document, role: LinkRole, keys: set[LinkKey]
    ) -> set[LinkKey]:
        """Make the stored keys of one role match ``keys``; returns the new ones."""
        rows = await session.execute(
            select(DocumentLinkKey.id, DocumentLinkKey.kind, DocumentLinkKey.key_hash).where(
                DocumentLinkKey.document_id == document.id, DocumentLinkKey.role == role.value
            )
        )
        stored = {(kind, digest): key_id for key_id, kind, digest in rows.all()}
        wanted = {(key.kind.value, key.key_hash): key for key in keys}
        stale = [key_id for pair, key_id in stored.items() if pair not in wanted]
        if stale:
            await session.execute(delete(DocumentLinkKey).where(DocumentLinkKey.id.in_(stale)))
        added = {pair: key for pair, key in wanted.items() if pair not in stored}
        if added:
            statement = insert_for(session, DocumentLinkKey).values(
                [
                    {
                        "id": uuid4(),
                        "organization_id": document.organization_id,
                        "document_id": document.id,
                        "role": role.value,
                        "kind": kind,
                        "key_hash": digest,
                        "label": key.label,
                    }
                    for (kind, digest), key in sorted(added.items())
                ]
            )
            # Two syncs of one document may write the same key at the same time.
            await session.execute(statement.on_conflict_do_nothing())
        return set(added.values())

    async def documents_with(
        self,
        session: AsyncSession,
        organization_id: UUID,
        hashes: Iterable[str],
        role: LinkRole,
        *,
        exclude_id: UUID,
        limit: int,
    ) -> list[UUID]:
        """Documents that hold one of the keys in ``role`` (newest rows first)."""
        wanted = sorted(set(hashes))
        if not wanted:
            return []
        rows = await session.execute(
            select(DocumentLinkKey.document_id)
            .where(
                DocumentLinkKey.organization_id == organization_id,
                DocumentLinkKey.key_hash.in_(wanted),
                DocumentLinkKey.role == role.value,
                DocumentLinkKey.document_id != exclude_id,
            )
            .group_by(DocumentLinkKey.document_id)
            .order_by(func.max(DocumentLinkKey.created_at).desc(), DocumentLinkKey.document_id)
            .limit(limit)
        )
        return list(rows.scalars())

    async def names_with(
        self, session: AsyncSession, organization_id: UUID, hashes: Iterable[str]
    ) -> set[str]:
        """The hashes that some document of the organization has as a name."""
        wanted = sorted(set(hashes))
        found: set[str] = set()
        for at in range(0, len(wanted), _HASHES_PER_QUERY):
            rows = await session.execute(
                select(DocumentLinkKey.key_hash)
                .distinct()
                .where(
                    DocumentLinkKey.organization_id == organization_id,
                    DocumentLinkKey.key_hash.in_(wanted[at : at + _HASHES_PER_QUERY]),
                    DocumentLinkKey.role == LinkRole.name.value,
                )
            )
            found.update(rows.scalars())
        return found

    async def documents_that_write(
        self,
        session: AsyncSession,
        organization_id: UUID,
        titles: Sequence[str],
        *,
        exclude_id: UUID,
        limit: int,
    ) -> list[UUID]:
        """Documents whose text may hold one of the titles; their own sync decides.

        PostgreSQL answers from the full-text index of the chunks. SQLite (tests) scans.
        """
        if session.get_bind().dialect.name == "postgresql":
            holds = [
                DocumentChunk.text_search_vector.op("@@")(func.phraseto_tsquery("english", title))
                for title in titles
            ]
        else:
            holds = [DocumentChunk.text.icontains(title, autoescape=True) for title in titles]
        rows = await session.execute(
            select(DocumentChunk.document_id)
            .distinct()
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                Document.organization_id == organization_id,
                Document.id != exclude_id,
                or_(*holds),
            )
            .limit(limit)
        )
        return list(rows.scalars())

    async def identifiers_of(
        self, session: AsyncSession, document: Document
    ) -> dict[str, tuple[str, set[str]]]:
        """``key hash -> (label, roles)`` of the document's identifiers."""
        rows = await session.execute(
            select(DocumentLinkKey.key_hash, DocumentLinkKey.label, DocumentLinkKey.role).where(
                DocumentLinkKey.document_id == document.id,
                DocumentLinkKey.kind == LinkKind.identifier.value,
            )
        )
        found: dict[str, tuple[str, set[str]]] = {}
        for digest, label, role in rows.all():
            found.setdefault(digest, (label or "", set()))[1].add(role)
        return found

    async def holders(
        self,
        session: AsyncSession,
        organization_id: UUID,
        hashes: Sequence[str],
        *,
        inactive: Sequence[str],
        max_documents: int,
    ) -> list[tuple[str, UUID, str]]:
        """``(key hash, document, role)`` of the active documents holding the keys.

        Keys that more than ``max_documents`` documents hold are left out.
        """
        rare = (
            select(DocumentLinkKey.key_hash)
            .where(
                DocumentLinkKey.organization_id == organization_id,
                DocumentLinkKey.key_hash.in_(list(hashes)),
            )
            .group_by(DocumentLinkKey.key_hash)
            .having(func.count(func.distinct(DocumentLinkKey.document_id)) <= max_documents)
        )
        rows = await session.execute(
            select(DocumentLinkKey.key_hash, DocumentLinkKey.document_id, DocumentLinkKey.role)
            .join(Document, Document.id == DocumentLinkKey.document_id)
            .where(
                DocumentLinkKey.organization_id == organization_id,
                DocumentLinkKey.key_hash.in_(rare),
                Document.organization_id == organization_id,
                Document.status.not_in(inactive),
            )
            .order_by(DocumentLinkKey.key_hash, DocumentLinkKey.document_id)
        )
        return [(digest, document_id, role) for digest, document_id, role in rows.all()]
