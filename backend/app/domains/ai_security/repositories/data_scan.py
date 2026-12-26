"""Data scan policies, the places of documents they cover, and rescan runs (R19-06)."""

from __future__ import annotations

from collections.abc import Collection as Ids
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import ColumnElement, and_, case, func, or_, select, union_all, update
from sqlalchemy.engine import CursorResult
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.ai_content import DataScanPolicy, DataScanRun, RescanStatus
from app.models.collection import Collection, CollectionDocument
from app.models.connector import ExternalItem, ExternalSource
from app.models.connector_source import SourceDocument
from app.models.document import Document, DocumentChunk
from app.models.enums import DocumentStatus

# The last ingestion of these did not finish. When it was a new version, the text from before is
# still stored, and the assistant may read it.
LEFTOVER_STATUSES = (
    DocumentStatus.failed.value,
    DocumentStatus.quarantined.value,
    DocumentStatus.blocked.value,
)
ACTIVE_RUN = (RescanStatus.queued.value, RescanStatus.running.value)


def _scannable() -> ColumnElement[bool]:
    """Indexed, or left over with stored text."""
    has_text = (
        select(DocumentChunk.id).where(DocumentChunk.document_id == Document.id).correlate(Document)
    ).exists()
    return or_(
        Document.status == DocumentStatus.indexed.value,
        and_(Document.status.in_(LEFTOVER_STATUSES), has_text),
    )


@dataclass
class Places:
    """Where a document lies, for the scope of a policy."""

    collection_ids: set[UUID] = field(default_factory=set)
    source_ids: set[UUID] = field(default_factory=set)


class DataScanPolicyRepository:
    async def list_all(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int,
        only_enabled: bool = False,
    ) -> list[DataScanPolicy]:
        stmt = (
            select(DataScanPolicy)
            .where(DataScanPolicy.organization_id == organization_id)
            .order_by(DataScanPolicy.name, DataScanPolicy.id)
            .limit(limit)
        )
        if only_enabled:
            stmt = stmt.where(DataScanPolicy.enabled.is_(True))
        return list((await session.execute(stmt)).scalars().all())

    async def count(self, session: AsyncSession, *, organization_id: UUID) -> int:
        stmt = select(func.count(DataScanPolicy.id)).where(
            DataScanPolicy.organization_id == organization_id
        )
        return int(await session.scalar(stmt) or 0)

    async def lock(
        self, session: AsyncSession, *, organization_id: UUID, policy_id: UUID
    ) -> DataScanPolicy | None:
        stmt = (
            select(DataScanPolicy)
            .where(
                DataScanPolicy.organization_id == organization_id, DataScanPolicy.id == policy_id
            )
            .with_for_update()
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def known_scope_ids(
        self, session: AsyncSession, *, organization_id: UUID, model: Any, ids: Ids[UUID]
    ) -> set[UUID]:
        if not ids:
            return set()
        stmt = select(model.id).where(model.organization_id == organization_id, model.id.in_(ids))
        return set((await session.execute(stmt)).scalars().all())

    async def known_collections(
        self, session: AsyncSession, *, organization_id: UUID, ids: Ids[UUID]
    ) -> set[UUID]:
        return await self.known_scope_ids(
            session, organization_id=organization_id, model=Collection, ids=ids
        )

    async def known_sources(
        self, session: AsyncSession, *, organization_id: UUID, ids: Ids[UUID]
    ) -> set[UUID]:
        return await self.known_scope_ids(
            session, organization_id=organization_id, model=ExternalSource, ids=ids
        )


class ScanTargetRepository:
    async def lock_document(
        self, session: AsyncSession, *, organization_id: UUID, document_id: UUID
    ) -> Document | None:
        stmt = (
            select(Document)
            .where(Document.id == document_id, Document.organization_id == organization_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def newest_chunk(
        self, session: AsyncSession, *, document_id: UUID
    ) -> tuple[str | None, datetime | None]:
        """``(index version, created at)``; an ingestion writes all its chunks anew."""
        stmt = (
            select(DocumentChunk.index_version, DocumentChunk.created_at)
            .where(DocumentChunk.document_id == document_id)
            .order_by(DocumentChunk.created_at.desc())
            .limit(1)
        )
        row = (await session.execute(stmt)).first()
        return (row[0], row[1]) if row is not None else (None, None)

    async def places(
        self, session: AsyncSession, *, organization_id: UUID, document_id: UUID
    ) -> Places:
        found = Places()
        collections = await session.execute(
            select(CollectionDocument.collection_id)
            .join(Collection, Collection.id == CollectionDocument.collection_id)
            .where(
                CollectionDocument.document_id == document_id,
                Collection.organization_id == organization_id,
            )
        )
        found.collection_ids.update(collections.scalars().all())
        direct = (
            select(ExternalItem.external_source_id)
            .join(Document, Document.connector_external_item_id == ExternalItem.id)
            .where(Document.id == document_id, ExternalItem.organization_id == organization_id)
        )
        linked = (
            select(ExternalItem.external_source_id)
            .join(SourceDocument, SourceDocument.external_item_id == ExternalItem.id)
            .where(
                SourceDocument.document_id == document_id,
                ExternalItem.organization_id == organization_id,
            )
        )
        sources = await session.execute(union_all(direct, linked))
        found.source_ids.update(item for item in sources.scalars().all() if item is not None)
        return found

    async def source_of_item(
        self, session: AsyncSession, *, organization_id: UUID, external_item_id: UUID
    ) -> UUID | None:
        stmt = select(ExternalItem.external_source_id).where(
            ExternalItem.id == external_item_id, ExternalItem.organization_id == organization_id
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def next_documents(
        self, session: AsyncSession, *, organization_id: UUID, after: UUID | None, limit: int
    ) -> list[UUID]:
        stmt = (
            select(Document.id)
            .where(Document.organization_id == organization_id, _scannable())
            .order_by(Document.id)
            .limit(limit)
        )
        if after is not None:
            stmt = stmt.where(Document.id > after)
        return list((await session.execute(stmt)).scalars().all())

    async def count_documents(self, session: AsyncSession, *, organization_id: UUID) -> int:
        stmt = select(func.count(Document.id)).where(
            Document.organization_id == organization_id, _scannable()
        )
        return int(await session.scalar(stmt) or 0)

    async def index_versions(self, session: AsyncSession, *, document_id: UUID) -> list[str | None]:
        """Newest first. An ingestion that failed can leave chunks of two versions."""
        stmt = (
            select(DocumentChunk.index_version)
            .where(DocumentChunk.document_id == document_id)
            .group_by(DocumentChunk.index_version)
            .order_by(func.max(DocumentChunk.created_at).desc())
        )
        return list((await session.execute(stmt)).scalars().all())

    async def passages(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        document_id: UUID,
        index_version: str | None,
        limit: int,
    ) -> list[tuple[int, int | None, str]]:
        """``(chunk index, page, text)`` of the chunks that hold the whole text of the index
        version: parents and chunks without a parent."""
        rows = await session.execute(
            select(DocumentChunk.chunk_index, DocumentChunk.page_number, DocumentChunk.text)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.document_id == document_id,
                Document.organization_id == organization_id,
                DocumentChunk.parent_chunk_id.is_(None),
                DocumentChunk.index_version == index_version,
            )
            .order_by(DocumentChunk.chunk_index)
            .limit(limit)
        )
        return [(row[0], row[1], row[2]) for row in rows.all()]


class DataScanRunRepository:
    async def by_key(
        self, session: AsyncSession, *, organization_id: UUID, key: str
    ) -> DataScanRun | None:
        stmt = select(DataScanRun).where(
            DataScanRun.organization_id == organization_id, DataScanRun.idempotency_key == key
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def active(self, session: AsyncSession, *, organization_id: UUID) -> DataScanRun | None:
        stmt = (
            select(DataScanRun)
            .where(
                DataScanRun.organization_id == organization_id, DataScanRun.status.in_(ACTIVE_RUN)
            )
            .with_for_update()
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def latest(
        self, session: AsyncSession, *, organization_id: UUID, status: str | None = None
    ) -> DataScanRun | None:
        stmt = (
            select(DataScanRun)
            .where(DataScanRun.organization_id == organization_id)
            .order_by(DataScanRun.created_at.desc(), DataScanRun.id.desc())
            .limit(1)
        )
        if status is not None:
            stmt = stmt.where(DataScanRun.status == status)
        return (await session.execute(stmt)).scalar_one_or_none()

    async def lock_due(
        self, session: AsyncSession, *, run_id: UUID, now: datetime
    ) -> DataScanRun | None:
        """The run when it is unfinished and no other worker holds it."""
        stmt = (
            select(DataScanRun)
            .where(
                DataScanRun.id == run_id,
                DataScanRun.status.in_(ACTIVE_RUN),
                DataScanRun.next_batch_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
        return (await session.execute(stmt)).scalar_one_or_none()

    async def begin_attempt(
        self, session: AsyncSession, *, run_id: UUID, lease: datetime, document_id: UUID
    ) -> int:
        """Count a try of the document before it starts, so a try that kills the worker is
        counted too. 0 when the lease is no longer ours."""
        again = DataScanRun.attempt_document_id == document_id
        result = await session.execute(
            update(DataScanRun)
            .where(
                DataScanRun.id == run_id,
                DataScanRun.status == RescanStatus.running.value,
                DataScanRun.next_batch_at == lease,
            )
            .values(
                attempts=case((again, DataScanRun.attempts + 1), else_=1),
                attempt_document_id=document_id,
            )
            .execution_options(synchronize_session=False)
        )
        assert isinstance(result, CursorResult)
        if not result.rowcount:
            return 0
        attempts = await session.scalar(
            select(DataScanRun.attempts).where(DataScanRun.id == run_id)
        )
        return int(attempts or 0)

    async def advance(
        self,
        session: AsyncSession,
        *,
        run_id: UUID,
        lease: datetime,
        cursor: UUID,
        failed: bool,
        next_batch_at: datetime,
    ) -> bool:
        """Book one document. False when the lease is no longer ours: another worker went on."""
        result = await session.execute(
            update(DataScanRun)
            .where(
                DataScanRun.id == run_id,
                DataScanRun.status == RescanStatus.running.value,
                DataScanRun.next_batch_at == lease,
            )
            .values(
                cursor_document_id=cursor,
                documents_scanned=DataScanRun.documents_scanned + 1,
                documents_failed=DataScanRun.documents_failed + int(failed),
                next_batch_at=next_batch_at,
                attempt_document_id=None,
                attempts=0,
            )
            .execution_options(synchronize_session=False)
        )
        assert isinstance(result, CursorResult)
        return bool(result.rowcount)

    async def due(
        self, session: AsyncSession, *, before: datetime, limit: int
    ) -> list[tuple[UUID, UUID]]:
        """Runs whose next batch is overdue: their task was lost or their worker was killed."""
        stmt = (
            select(DataScanRun.organization_id, DataScanRun.id)
            .where(DataScanRun.status.in_(ACTIVE_RUN), DataScanRun.next_batch_at <= before)
            .order_by(DataScanRun.next_batch_at)
            .limit(limit)
        )
        return [(row[0], row[1]) for row in (await session.execute(stmt)).all()]
