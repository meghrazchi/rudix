"""Findings: written by scans, reviewed by administrators, counted for insights (R19-06)."""

from __future__ import annotations

from collections.abc import Collection as Ids
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_content import ContentDetector, ContentFinding, FindingStatus
from app.models.collection import Collection, CollectionDocument
from app.models.document import Document
from app.models.enums import DocumentStatus

_OPEN = FindingStatus.open.value


@dataclass(frozen=True)
class FindingFilters:
    status: str | None = None
    detector_id: UUID | None = None
    document_id: UUID | None = None
    confidence: str | None = None
    over_shared: bool | None = None


@dataclass(frozen=True)
class DetectorCount:
    detector_id: UUID
    name: str
    kind: str
    findings: int
    over_shared: int


@dataclass(frozen=True)
class CollectionCount:
    collection_id: UUID
    name: str
    documents: int


@dataclass(frozen=True)
class Coverage:
    documents: int
    scanned: int
    restricted: int
    oldest_scan_at: datetime | None


class FindingRepository:
    async def for_document(
        self, session: AsyncSession, *, organization_id: UUID, document_id: UUID
    ) -> list[ContentFinding]:
        stmt = select(ContentFinding).where(
            ContentFinding.organization_id == organization_id,
            ContentFinding.document_id == document_id,
        )
        return list((await session.execute(stmt)).scalars().all())

    async def lock(
        self, session: AsyncSession, *, organization_id: UUID, finding_id: UUID
    ) -> ContentFinding | None:
        stmt = (
            select(ContentFinding)
            .where(
                ContentFinding.organization_id == organization_id, ContentFinding.id == finding_id
            )
            .with_for_update()
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def page(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        filters: FindingFilters,
        keyset: Sequence[Any] | None,
        limit: int,
    ) -> list[tuple[ContentFinding, str, str, Document]]:
        """``(finding, detector name, detector kind, document)``, newest first."""
        finding = ContentFinding
        wanted: list[ColumnElement[bool]] = [finding.organization_id == organization_id]
        if filters.status is not None:
            wanted.append(finding.status == filters.status)
        if filters.detector_id is not None:
            wanted.append(finding.detector_id == filters.detector_id)
        if filters.document_id is not None:
            wanted.append(finding.document_id == filters.document_id)
        if filters.confidence is not None:
            wanted.append(finding.confidence == filters.confidence)
        if filters.over_shared is not None:
            wanted.append(finding.over_shared.is_(filters.over_shared))
        if keyset is not None:
            wanted.append(tuple_(finding.last_seen_at, finding.id) < tuple(keyset))
        stmt = (
            select(finding, ContentDetector.name, ContentDetector.kind, Document)
            .join(ContentDetector, ContentDetector.id == finding.detector_id)
            .join(Document, Document.id == finding.document_id)
            .where(*wanted)
            .order_by(finding.last_seen_at.desc(), finding.id.desc())
            .limit(limit)
        )
        return [(row[0], row[1], row[2], row[3]) for row in (await session.execute(stmt)).all()]

    async def by_detector(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> list[DetectorCount]:
        """Open findings; at most one row per detector."""
        finding = ContentFinding
        stmt = (
            select(
                ContentDetector.id,
                ContentDetector.name,
                ContentDetector.kind,
                func.count(finding.id),
                func.count(finding.id).filter(finding.over_shared.is_(True)),
            )
            .join(finding, finding.detector_id == ContentDetector.id)
            .where(
                ContentDetector.organization_id == organization_id,
                finding.organization_id == organization_id,
                finding.status == _OPEN,
            )
            .group_by(ContentDetector.id, ContentDetector.name, ContentDetector.kind)
            .order_by(func.count(finding.id).desc(), ContentDetector.name)
        )
        return [DetectorCount(*row) for row in (await session.execute(stmt)).all()]

    async def by_collection(
        self, session: AsyncSession, *, organization_id: UUID, limit: int
    ) -> list[CollectionCount]:
        """The collections with the most documents that have an open finding."""
        documents = func.count(func.distinct(ContentFinding.document_id))
        stmt = (
            select(Collection.id, Collection.name, documents)
            .join(CollectionDocument, CollectionDocument.collection_id == Collection.id)
            .join(ContentFinding, ContentFinding.document_id == CollectionDocument.document_id)
            .where(
                Collection.organization_id == organization_id,
                ContentFinding.organization_id == organization_id,
                ContentFinding.status == _OPEN,
            )
            .group_by(Collection.id, Collection.name)
            .order_by(documents.desc(), Collection.name)
            .limit(limit)
        )
        return [CollectionCount(*row) for row in (await session.execute(stmt)).all()]

    async def over_shared_documents(self, session: AsyncSession, *, organization_id: UUID) -> int:
        stmt = select(func.count(func.distinct(ContentFinding.document_id))).where(
            ContentFinding.organization_id == organization_id,
            ContentFinding.status == _OPEN,
            ContentFinding.over_shared.is_(True),
        )
        return int(await session.scalar(stmt) or 0)

    async def coverage(self, session: AsyncSession, *, organization_id: UUID) -> Coverage:
        stmt = select(
            func.count(Document.id),
            func.count(Document.data_scanned_at),
            func.count(Document.id).filter(Document.restricted_from_ai.is_(True)),
            func.min(Document.data_scanned_at),
        ).where(
            Document.organization_id == organization_id,
            Document.status == DocumentStatus.indexed.value,
        )
        row = (await session.execute(stmt)).one()
        return Coverage(row[0], row[1], row[2], row[3])

    # --- the over-shared sweep ----------------------------------------------------------

    async def organizations_with_findings(
        self, session: AsyncSession, *, after: UUID | None, limit: int
    ) -> list[UUID]:
        stmt = select(ContentFinding.organization_id).distinct()
        if after is not None:
            stmt = stmt.where(ContentFinding.organization_id > after)
        stmt = stmt.order_by(ContentFinding.organization_id).limit(limit)
        return list((await session.execute(stmt)).scalars().all())

    async def documents_with_findings(
        self, session: AsyncSession, *, organization_id: UUID, after: UUID | None, limit: int
    ) -> list[UUID]:
        stmt = (
            select(ContentFinding.document_id)
            .distinct()
            .where(
                ContentFinding.organization_id == organization_id,
                ContentFinding.status != FindingStatus.remediated.value,
            )
            .order_by(ContentFinding.document_id)
            .limit(limit)
        )
        if after is not None:
            stmt = stmt.where(ContentFinding.document_id > after)
        return list((await session.execute(stmt)).scalars().all())

    async def set_over_shared(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        document_ids: Ids[UUID],
        over_shared: Ids[UUID],
    ) -> int:
        """Write only the rows whose flag is wrong; return how many changed."""
        finding = ContentFinding
        changed = 0
        for value, wrong in (
            (True, finding.document_id.in_(over_shared)),
            (False, finding.document_id.not_in(over_shared)),
        ):
            result: Any = await session.execute(
                update(finding)
                .where(
                    finding.organization_id == organization_id,
                    finding.document_id.in_(document_ids),
                    finding.over_shared.is_(not value),
                    wrong,
                )
                .values(over_shared=value)
                .execution_options(synchronize_session=False)
            )
            changed += result.rowcount
        return changed
