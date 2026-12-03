"""Postgres side of the references found in text (R14-05).

Queries name the organization, except ``for_source`` and ``chunk_texts``, which take a
document id the caller loaded with an organization filter (and RLS applies). ``replace_for_source`` keeps what an admin decided,
``outgoing_edge_rows`` returns what becomes a ``REFERENCES`` edge from the document (both
documents active), and the admin methods list candidates and record decisions.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import and_, delete, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.domains.documents.extraction.reference_extractor import normalize_url
from app.domains.graph.services.reference_resolution import TargetDoc
from app.models.connector import ExternalItem
from app.models.document import Document, DocumentChunk
from app.models.document_reference import (
    DocumentReference,
    ReferenceMatchKind,
    ReferenceStatus,
)

_ACTIVE_EDGE_STATUSES = (ReferenceStatus.resolved.value, ReferenceStatus.approved.value)


@dataclass(frozen=True)
class DesiredReference:
    """One reference found by a scan, ready to be stored."""

    target_id: UUID
    match_kind: str
    mention_hash: str
    anchor: str
    page_number: int | None
    chunk_id: UUID | None
    confidence: float
    candidate_count: int
    status: str


@dataclass(frozen=True)
class ChunkText:
    chunk_id: UUID
    page_number: int | None
    text: str


class DocumentReferenceRepository:
    async def load_targets(
        self,
        session: AsyncSession,
        organization_id: UUID,
        *,
        exclude_id: UUID,
        inactive: Sequence[str],
        limit: int,
    ) -> list[TargetDoc]:
        rows = await session.execute(
            select(Document.id, Document.filename)
            .where(
                Document.organization_id == organization_id,
                Document.id != exclude_id,
                Document.status.not_in(inactive),
            )
            .order_by(Document.created_at.desc(), Document.id)
            .limit(limit)
        )
        return [TargetDoc(str(doc_id), name) for doc_id, name in rows.all()]

    async def load_url_targets(
        self,
        session: AsyncSession,
        organization_id: UUID,
        *,
        exclude_id: UUID,
        inactive: Sequence[str],
        urls: set[str],
        limit: int,
    ) -> dict[str, set[str]]:
        """Normalized link -> ids of the organization's documents that live at it.

        A document lives at the source URL of its connector item or at its ``source``.
        """
        hosts = {host for url in urls if (host := _host(url))}
        found: dict[str, set[str]] = {}
        for host in sorted(hosts):
            pattern = f"%{_escape_like(host)}%"
            rows = await session.execute(
                select(Document.id, ExternalItem.source_url, Document.source)
                .outerjoin(ExternalItem, ExternalItem.id == Document.connector_external_item_id)
                .where(
                    Document.organization_id == organization_id,
                    Document.id != exclude_id,
                    Document.status.not_in(inactive),
                    or_(
                        ExternalItem.source_url.ilike(pattern, escape="\\"),
                        Document.source.ilike(pattern, escape="\\"),
                    ),
                )
                .order_by(Document.id)
                .limit(limit)
            )
            for doc_id, item_url, source in rows.all():
                for candidate in (item_url, source):
                    normalized = normalize_url(candidate) if candidate else None
                    if normalized in urls:
                        found.setdefault(normalized, set()).add(str(doc_id))
        return found

    async def chunk_texts(
        self, session: AsyncSession, document_id: UUID, *, max_chars: int
    ) -> list[ChunkText]:
        """Text chunks in reading order (latest index version per position), capped."""
        rows = await session.execute(
            select(
                DocumentChunk.id,
                DocumentChunk.page_number,
                DocumentChunk.text,
                DocumentChunk.chunk_index,
            )
            .where(
                DocumentChunk.document_id == document_id,
                DocumentChunk.chunk_type == "text",
                or_(DocumentChunk.chunk_level.is_(None), DocumentChunk.chunk_level == 0),
            )
            .order_by(DocumentChunk.chunk_index, DocumentChunk.index_version.desc())
        )
        chunks: list[ChunkText] = []
        seen: set[int] = set()
        total = 0
        for chunk_id, page, text, index in rows.all():
            if index in seen:
                continue
            seen.add(index)
            chunks.append(ChunkText(chunk_id, page, text[: max_chars - total]))
            total += len(chunks[-1].text)
            if total >= max_chars:
                break
        return chunks

    async def for_source(self, session: AsyncSession, source_id: UUID) -> list[DocumentReference]:
        rows = await session.execute(
            select(DocumentReference).where(DocumentReference.source_document_id == source_id)
        )
        return list(rows.scalars())

    async def replace_for_source(
        self,
        session: AsyncSession,
        organization_id: UUID,
        source_id: UUID,
        desired: Sequence[DesiredReference],
    ) -> None:
        """Make the stored rows of ``source_id`` match a scan; decisions are kept.

        An approved or rejected row keeps its status; a rejected row stays even when the
        mention disappears (so it is not asked again); everything else is rewritten, and
        rows the scan no longer finds are deleted.
        """
        # A savepoint keeps a conflict (a concurrent scan of the same document) from
        # poisoning the shared session; the caller sees the error, the session stays usable.
        async with session.begin_nested():
            existing = {
                (row.target_document_id, row.mention_hash): row
                for row in await self.for_source(session, source_id)
            }
            wanted: set[tuple[UUID, str]] = set()
            for item in desired:
                key = (item.target_id, item.mention_hash)
                wanted.add(key)
                row = existing.get(key)
                if row is None:
                    session.add(
                        DocumentReference(
                            organization_id=organization_id,
                            source_document_id=source_id,
                            target_document_id=item.target_id,
                            match_kind=item.match_kind,
                            mention_hash=item.mention_hash,
                            anchor=item.anchor,
                            page_number=item.page_number,
                            chunk_id=item.chunk_id,
                            confidence=item.confidence,
                            candidate_count=item.candidate_count,
                            status=item.status,
                        )
                    )
                    continue
                row.anchor, row.page_number, row.chunk_id = (
                    item.anchor,
                    item.page_number,
                    item.chunk_id,
                )
                row.candidate_count = item.candidate_count
                if row.status in (ReferenceStatus.approved.value, ReferenceStatus.rejected.value):
                    continue
                row.match_kind, row.confidence, row.status = (
                    item.match_kind,
                    item.confidence,
                    item.status,
                )
            stale = [
                row.id
                for key, row in existing.items()
                if key not in wanted and row.status != ReferenceStatus.rejected.value
            ]
            if stale:
                await session.execute(
                    delete(DocumentReference).where(
                        DocumentReference.id.in_(stale),
                        DocumentReference.organization_id == organization_id,
                    )
                )

    async def outgoing_edge_rows(
        self,
        session: AsyncSession,
        organization_id: UUID,
        document_id: UUID,
        *,
        inactive: Sequence[str],
    ) -> list[DocumentReference]:
        """Rows that are edges from the document, strongest first; both documents active.

        Edges into the document are the rows of other sources: their own syncs own them.
        """
        source, target = aliased(Document), aliased(Document)
        rows = await session.execute(
            select(DocumentReference)
            .join(source, source.id == DocumentReference.source_document_id)
            .join(target, target.id == DocumentReference.target_document_id)
            .where(
                DocumentReference.organization_id == organization_id,
                DocumentReference.status.in_(_ACTIVE_EDGE_STATUSES),
                DocumentReference.source_document_id == document_id,
                and_(
                    source.organization_id == organization_id,
                    target.organization_id == organization_id,
                    source.status.not_in(inactive),
                    target.status.not_in(inactive),
                ),
            )
            .order_by(DocumentReference.confidence.desc(), DocumentReference.id)
        )
        return list(rows.scalars())

    # --- admin review -------------------------------------------------------------------

    async def list_for_review(
        self,
        session: AsyncSession,
        organization_id: UUID,
        *,
        status: str | None,
        limit: int,
        offset: int,
        inactive: Sequence[str] = (),
    ) -> tuple[list[DocumentReference], int]:
        """Candidates whose two documents are both active (others never become edges)."""
        source, target = aliased(Document), aliased(Document)
        conditions = _active_pair(organization_id, source, target, inactive)
        if status:
            conditions.append(DocumentReference.status == status)
        total = await session.scalar(
            select(func.count())
            .select_from(DocumentReference)
            .join(source, source.id == DocumentReference.source_document_id)
            .join(target, target.id == DocumentReference.target_document_id)
            .where(*conditions)
        )
        rows = await session.execute(
            select(DocumentReference)
            .join(source, source.id == DocumentReference.source_document_id)
            .join(target, target.id == DocumentReference.target_document_id)
            .where(*conditions)
            .order_by(DocumentReference.created_at.desc(), DocumentReference.id)
            .limit(limit)
            .offset(offset)
        )
        return list(rows.scalars()), int(total or 0)

    async def get(
        self,
        session: AsyncSession,
        organization_id: UUID,
        reference_id: UUID,
        *,
        inactive: Sequence[str] = (),
    ) -> DocumentReference | None:
        source, target = aliased(Document), aliased(Document)
        return await session.scalar(
            select(DocumentReference)
            .join(source, source.id == DocumentReference.source_document_id)
            .join(target, target.id == DocumentReference.target_document_id)
            .where(
                DocumentReference.id == reference_id,
                *_active_pair(organization_id, source, target, inactive),
            )
        )

    async def decide(
        self,
        session: AsyncSession,
        row: DocumentReference,
        *,
        approve: bool,
        reviewer_id: UUID | None,
        approved_confidence: float,
    ) -> list[DocumentReference]:
        """Record a decision; approving a mention rejects its other pending targets
        and the target the utility pass resolved for it.

        Returns the rows that changed.
        """
        now = datetime.now(UTC)
        changed: list[DocumentReference] = [row]
        row.status = (ReferenceStatus.approved if approve else ReferenceStatus.rejected).value
        row.reviewer_id, row.reviewed_at = reviewer_id, now
        if approve:
            row.confidence = max(row.confidence, approved_confidence)
            siblings = await session.execute(
                select(DocumentReference).where(
                    DocumentReference.organization_id == row.organization_id,
                    DocumentReference.source_document_id == row.source_document_id,
                    DocumentReference.mention_hash == row.mention_hash,
                    DocumentReference.id != row.id,
                    or_(
                        DocumentReference.status == ReferenceStatus.pending.value,
                        # the utility pass's own pick yields to the admin's choice
                        and_(
                            DocumentReference.status == ReferenceStatus.resolved.value,
                            DocumentReference.match_kind == ReferenceMatchKind.utility.value,
                        ),
                    ),
                )
            )
            for sibling in siblings.scalars():
                sibling.status = ReferenceStatus.rejected.value
                sibling.reviewer_id, sibling.reviewed_at = reviewer_id, now
                changed.append(sibling)
        await session.flush()
        return changed


def _active_pair(
    organization_id: UUID, source: Any, target: Any, inactive: Sequence[str]
) -> list[Any]:
    return [
        DocumentReference.organization_id == organization_id,
        source.organization_id == organization_id,
        target.organization_id == organization_id,
        source.status.not_in(inactive),
        target.status.not_in(inactive),
    ]


def _host(url: str) -> str | None:
    from urllib.parse import urlsplit

    return urlsplit(url).hostname


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
