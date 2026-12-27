"""``SUPERSEDES`` and ``VERSION_OF`` relations: which document is the newer one.

``SUPERSEDES`` (replacement -> old document) is explicit: ``superseded_by_document_id`` set by
a person, or a sentence of one of the documents ("This guide replaces ...", found by the
references builder and stored with its intent).

``VERSION_OF`` (newer -> older) comes from the names. File names that differ only in a version
("Policy v1", "Policy v2 final") form a family; the version decides the order, whatever the
upload order was, and the upload time decides between names without one. A name alone is not
enough: every folder has a "README" and every month an "invoice.pdf". So the two texts must
share sentences too, half of them when no version is named. Two connector items with the same
name and no version are two files: a source changes an item in place. Only the direct
neighbours are returned, so a chain stays a chain.

``same_owner`` on a relation says that both documents came from one person or connection. The
chat only leaves an old document out of the context when that holds or a person set the link,
so nobody can hide another person's document by uploading a "newer version" of it.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePath
from typing import Any
from uuid import UUID

from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.graph.relation_events import request_relation_sync
from app.domains.documents.extraction.document_names import (
    NameVersion,
    shared_sentences,
    version_of_name,
)
from app.domains.documents.extraction.reference_intent import REPLACED_BY, REPLACES
from app.domains.graph.repositories.document_reference_repository import (
    DocumentReferenceRepository,
)
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.link_keys import key_hash
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, cap
from app.domains.graph.services.relation_builders.stated import same_owner, stated_relations
from app.models.connector import ExternalItem
from app.models.document import Document
from app.models.document_relation import (
    DocumentLinkKey,
    LinkKind,
    LinkRole,
    StoredDocumentRelation,
)

FILENAME_VERSION_CONFIDENCE = 0.7
NUMBERED_VERSION_CONFIDENCE = 0.9
MAX_FAMILY = 50
# Neighbours whose text is compared, on each side.
_MAX_COMPARED = 3
_COMPARED_CHARS = 60_000
_SHARED_NUMBERED, _SHARED_UNNUMBERED = 0.15, 0.5
_NO_NUMBER = (0, 0, 0)

_Place = tuple[tuple[int, ...], int, datetime, str]


@dataclass(frozen=True)
class _Member:
    id: UUID
    filename: str
    checksum: str | None
    created_at: datetime
    owner: UUID | None
    connection: UUID | None
    version: NameVersion


def _places(members: Sequence[_Member]) -> dict[UUID, _Place]:
    """Sort keys: a name without a version follows the latest version uploaded before it."""
    places: dict[UUID, _Place] = {}
    latest: tuple[int, ...] = _NO_NUMBER
    for member in sorted(members, key=lambda m: (m.created_at, str(m.id))):
        order = member.version.order
        numbers = order[:3] if member.version.numbered else latest
        latest = max(latest, numbers)
        places[member.id] = (numbers, order[-1] if order else 0, member.created_at, str(member.id))
    return places


class VersionsBuilder:
    name = "versions"
    relation_types = (DocumentRelationType.VERSION_OF, DocumentRelationType.SUPERSEDES)

    def __init__(self, repository: DocumentReferenceRepository | None = None) -> None:
        self._repository = repository or DocumentReferenceRepository()

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        org = str(document.organization_id)
        rows = [
            *await self._supersedes(session, document, org),
            *await stated_relations(
                session,
                document,
                {REPLACES: False, REPLACED_BY: True},
                DocumentRelationType.SUPERSEDES,
            ),
            *await self._versions(session, document, org),
        ]
        return cap(rows)

    async def _supersedes(
        self, session: AsyncSession, document: Document, org: str
    ) -> list[DocumentRelation]:
        """Pairs ``(newer, older)``; the other document must belong to the organization."""
        pairs: list[tuple[str, str]] = []
        in_org = Document.organization_id == document.organization_id
        active = Document.status.not_in(INACTIVE_STATUSES)
        if document.superseded_by_document_id is not None:
            found = await session.execute(
                select(Document.id).where(
                    in_org, active, Document.id == document.superseded_by_document_id
                )
            )
            pairs.extend((str(newer), str(document.id)) for newer in found.scalars())
        replaced = await session.execute(
            select(Document.id).where(
                in_org, active, Document.superseded_by_document_id == document.id
            )
        )
        pairs.extend((str(document.id), str(older)) for older in replaced.scalars())
        return [
            DocumentRelation(
                organization_id=org,
                relation_type=DocumentRelationType.SUPERSEDES,
                from_id=newer,
                to_id=older,
                source=RelationSource.METADATA,
            )
            for newer, older in pairs
            if newer != older
        ]

    async def _family(self, session: AsyncSession, document: Document) -> list[_Member]:
        """Active documents of the organization whose name is in the document's family."""
        own = version_of_name(PurePath(document.filename).stem)
        named = select(DocumentLinkKey.document_id).where(
            DocumentLinkKey.organization_id == document.organization_id,
            DocumentLinkKey.key_hash == key_hash(LinkKind.family, own.family),
            DocumentLinkKey.role == LinkRole.name.value,
        )
        rows = await session.execute(
            select(
                Document.id,
                Document.filename,
                Document.checksum,
                Document.created_at,
                Document.uploaded_by_user_id,
                ExternalItem.connection_id,
            )
            .outerjoin(ExternalItem, ExternalItem.id == Document.connector_external_item_id)
            .where(
                Document.organization_id == document.organization_id,
                Document.status.not_in(INACTIVE_STATUSES),
                Document.duplicate_of_document_id.is_(None),
                or_(
                    Document.id == document.id,
                    Document.id.in_(named),
                    func.lower(Document.filename) == document.filename.lower(),
                ),
            )
            .order_by(Document.created_at.desc(), Document.id)
            .limit(MAX_FAMILY)
        )
        members = [
            _Member(*row, version=version_of_name(PurePath(row.filename).stem))
            for row in rows.all()
        ]
        # An exact copy belongs to its original (``DUPLICATE_OF``), not to the chain.
        originals: dict[str, _Member] = {}
        for member in reversed(members):
            if member.version.family == own.family:
                originals.setdefault(member.checksum or str(member.id), member)
        return list(originals.values())

    async def _confidence(
        self, session: AsyncSession, document: _Member, other: _Member, texts: dict[UUID, list[str]]
    ) -> float | None:
        """How sure it is that the two are versions of one document; ``None``: they are not."""
        numbered = document.version.numbered and other.version.numbered
        marked = document.version.order or other.version.order
        if not marked and document.connection is not None and other.connection is not None:
            return None
        for member in (document, other):
            if member.id not in texts:
                chunks = await self._repository.chunk_texts(
                    session, member.id, max_chars=_COMPARED_CHARS
                )
                texts[member.id] = [chunk.text for chunk in chunks]
        shared = shared_sentences(texts[document.id], texts[other.id])
        if shared is not None and shared < (_SHARED_NUMBERED if numbered else _SHARED_UNNUMBERED):
            return None
        return NUMBERED_VERSION_CONFIDENCE if numbered else FILENAME_VERSION_CONFIDENCE

    async def _versions(
        self, session: AsyncSession, document: Document, org: str
    ) -> list[DocumentRelation]:
        if document.duplicate_of_document_id is not None or not document.filename:
            return []
        members = await self._family(session, document)
        me = next((m for m in members if m.id == document.id), None)
        if me is None or len(members) < 2:
            return []
        places = _places(members)
        ordered = sorted(members, key=lambda m: places[m.id])
        at = ordered.index(me)
        texts: dict[UUID, list[str]] = {}
        found: list[tuple[_Member, _Member, float]] = []
        for side, newer in ((ordered[:at][::-1], False), (ordered[at + 1 :], True)):
            for other in side[:_MAX_COMPARED]:
                confidence = await self._confidence(session, me, other, texts)
                if confidence is not None:
                    found.append((other, me, confidence) if newer else (me, other, confidence))
                    break
        if len(found) == 2:
            await self._close_gap(session, older=found[0][1].id, newer=found[1][0].id)
        return [
            DocumentRelation(
                organization_id=org,
                relation_type=DocumentRelationType.VERSION_OF,
                from_id=str(newer.id),
                to_id=str(older.id),
                source=RelationSource.METADATA,
                confidence=confidence,
                properties=_owner(newer, older),
            )
            for newer, older, confidence in found
        ]

    @staticmethod
    async def _close_gap(session: AsyncSession, *, older: UUID, newer: UUID) -> None:
        """A version uploaded late sits between two that were neighbours until now."""
        direct = await session.scalar(
            select(StoredDocumentRelation.id).where(
                and_(
                    StoredDocumentRelation.from_document_id == newer,
                    StoredDocumentRelation.to_document_id == older,
                    StoredDocumentRelation.relation_type == DocumentRelationType.VERSION_OF.value,
                )
            )
        )
        if direct is not None:
            await request_relation_sync(session, [older, newer], reason="version_between")


def _owner(newer: _Member, older: _Member) -> dict[str, Any]:
    if same_owner((newer.owner, newer.connection), (older.owner, older.connection)):
        return {"same_owner": True}
    return {}
