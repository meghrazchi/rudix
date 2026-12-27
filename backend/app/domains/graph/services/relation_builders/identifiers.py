"""``SHARES_IDENTIFIER`` relations: an order and its invoice name the same number.

Two documents are related when they hold the same document number ("PO-4711") and only a few
documents do. A number that is the name of a document is left to ``REFERENCES``: two threads
that mention one ticket are related through the ticket. The number is the evidence.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.graph.relation_events import request_relation_sync
from app.domains.graph.repositories.link_key_repository import LinkKeyRepository
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, cap
from app.models.document import Document
from app.models.document_relation import LinkRole, StoredDocumentRelation

IDENTIFIER_CONFIDENCE = 0.8
# A number more documents hold is a customer, a template or a project, not one matter.
MAX_HOLDERS = 8
_MAX_IDENTIFIERS = 40
_MAX_COMMON = 50


class IdentifiersBuilder:
    name = "identifiers"
    relation_types = (DocumentRelationType.SHARES_IDENTIFIER,)

    def __init__(self, repository: LinkKeyRepository | None = None) -> None:
        self._repository = repository or LinkKeyRepository()

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        own = await self._repository.identifiers_of(session, document)
        mentioned = sorted(h for h, (_label, roles) in own.items() if LinkRole.name not in roles)
        mentioned = mentioned[:_MAX_IDENTIFIERS]
        if not mentioned:
            return []
        rows = await self._repository.holders(
            session,
            document.organization_id,
            mentioned,
            inactive=INACTIVE_STATUSES,
            max_documents=MAX_HOLDERS,
        )
        holders: dict[str, dict[UUID, set[str]]] = {}
        for digest, document_id, role in rows:
            holders.setdefault(digest, {}).setdefault(document_id, set()).add(role)
        shared: dict[UUID, list[str]] = {}
        for digest, found in holders.items():
            if any(LinkRole.name in roles for roles in found.values()):
                continue
            for document_id in found:
                if document_id != document.id:
                    shared.setdefault(document_id, []).append(own[digest][0])
        await self._forget_common(session, document, [h for h in mentioned if h not in holders])
        ranked = sorted(shared.items(), key=lambda pair: (-len(pair[1]), str(pair[0])))
        return cap(
            [
                DocumentRelation(
                    organization_id=str(document.organization_id),
                    relation_type=DocumentRelationType.SHARES_IDENTIFIER,
                    from_id=str(document.id),
                    to_id=str(other),
                    source=RelationSource.TEXT,
                    confidence=IDENTIFIER_CONFIDENCE,
                    properties={"anchor": ", ".join(sorted(labels)[:3])},
                )
                for other, labels in ranked
            ]
        )

    async def _forget_common(
        self, session: AsyncSession, document: Document, hashes: list[str]
    ) -> None:
        """A number that has just become common: its other holders drop their relations.

        Only holders that still have such a relation are matched again, so this ends.
        """
        others = await self._repository.documents_with(
            session,
            document.organization_id,
            hashes,
            LinkRole.mention,
            exclude_id=document.id,
            limit=_MAX_COMMON,
        )
        if not others:
            return
        rows = await session.execute(
            select(
                StoredDocumentRelation.from_document_id, StoredDocumentRelation.to_document_id
            ).where(
                StoredDocumentRelation.organization_id == document.organization_id,
                StoredDocumentRelation.relation_type
                == DocumentRelationType.SHARES_IDENTIFIER.value,
                StoredDocumentRelation.from_document_id.in_(others),
                StoredDocumentRelation.to_document_id.in_(others),
            )
        )
        stale = {doc_id for pair in rows.all() for doc_id in pair}
        if stale:
            await request_relation_sync(session, sorted(stale, key=str), reason="common_number")
