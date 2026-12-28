from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, cast
from uuid import UUID, uuid4

from sqlalchemy import delete, func, or_, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from app.application.graph.relation_events import request_relation_sync
from app.domains.documents.services.fts_config import fts_vector_expression
from app.models.document import Document, DocumentChunk, DocumentPage
from app.models.enums import DocumentStatus
from app.shared.pagination import CursorValue, apply_keyset


@dataclass(frozen=True)
class DocumentAccessRow:
    """What the resource-context builder reads of a document, and its status."""

    id: UUID
    uploaded_by_user_id: UUID | None
    connector_external_item_id: UUID | None
    ingestion_source: str | None
    status: str


ACCESS_COLUMNS = (
    Document.id,
    Document.uploaded_by_user_id,
    Document.connector_external_item_id,
    Document.ingestion_source,
    Document.status,
)


def _list_conditions(
    *,
    organization_id: UUID,
    status: str | None,
    review_status: str | None,
    quality_state: str | None,
    file_type: str | None,
    filename_query: str | None,
    language: str | None,
    exclude_statuses: Sequence[str] | None,
) -> list[ColumnElement[bool]]:
    """The filters of the document list, its total, and its access check."""
    conditions = [Document.organization_id == organization_id]
    for column, value in (
        (Document.status, status),
        (Document.review_status, review_status),
        (Document.quality_state, quality_state),
        (Document.file_type, file_type),
        (Document.language, language),
    ):
        if value is not None:
            conditions.append(column == value)
    if exclude_statuses:
        conditions.append(Document.status.not_in(list(exclude_statuses)))
    if name := (filename_query or "").strip():
        conditions.append(Document.filename.ilike(f"%{name}%"))
    return conditions


class DocumentRepository:
    async def create_document(
        self,
        session: AsyncSession,
        *,
        document_id: UUID | None = None,
        organization_id: UUID,
        uploaded_by_user_id: UUID,
        filename: str,
        file_type: str,
        storage_bucket: str,
        storage_object_key: str,
        checksum: str | None = None,
        status: str = DocumentStatus.uploaded.value,
        source: str | None = None,
        language: str | None = None,
        language_source: str | None = None,
        retention_class: str | None = None,
        notes: str | None = None,
        quality_state: str | None = None,
        quality_notes: str | None = None,
        tags: str | None = None,
        duplicate_of_document_id: UUID | None = None,
        security_scan_result: dict | None = None,
        dlp_scan_result: dict | None = None,
    ) -> Document:
        document_kwargs: dict[str, object] = {
            "organization_id": organization_id,
            "uploaded_by_user_id": uploaded_by_user_id,
            "filename": filename,
            "file_type": file_type,
            "storage_bucket": storage_bucket,
            "storage_object_key": storage_object_key,
            "checksum": checksum,
            "status": status,
            "source": source,
            "language": language,
            "language_source": language_source,
            "retention_class": retention_class,
            "notes": notes,
            "quality_state": quality_state or "unreviewed",
            "quality_notes": quality_notes,
            "tags": tags,
            "duplicate_of_document_id": duplicate_of_document_id,
            "security_scan_result": security_scan_result,
            "dlp_scan_result": dlp_scan_result,
        }
        if document_id is not None:
            document_kwargs["id"] = document_id

        document = Document(**document_kwargs)
        session.add(document)
        await session.flush()
        await session.refresh(document)
        return document

    async def find_active_document_id_by_checksum(
        self,
        session: AsyncSession,
        *,
        checksum: str,
        organization_id: UUID,
    ) -> UUID | None:
        """Return the ID of the first non-deleted, non-blocked document with this checksum in the org."""
        excluded_statuses = (
            DocumentStatus.deleted.value,
            DocumentStatus.deleting.value,
            DocumentStatus.blocked.value,
        )
        result = await session.execute(
            select(Document.id)
            .where(
                Document.organization_id == organization_id,
                Document.checksum == checksum,
                Document.status.not_in(excluded_statuses),
            )
            .limit(1)
        )
        row = result.scalar_one_or_none()
        return row if row is None else UUID(str(row))

    async def get_document(
        self, session: AsyncSession, *, document_id: UUID, organization_id: UUID
    ) -> Document | None:
        result = await session.execute(
            select(Document).where(
                Document.id == document_id,
                Document.organization_id == organization_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_document_by_id(
        self, session: AsyncSession, *, document_id: UUID
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        return result.scalar_one_or_none()

    async def list_documents(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        status: str | None = None,
        review_status: str | None = None,
        quality_state: str | None = None,
        file_type: str | None = None,
        filename_query: str | None = None,
        language: str | None = None,
        exclude_statuses: Sequence[str] | None = None,
        only_ids: Collection[UUID] | None = None,
        limit: int = 20,
        offset: int = 0,
        sort_by: str = "created_at",
        sort_order: str = "desc",
        keyset: Sequence[CursorValue] | None = None,
    ) -> list[Document]:
        """List the organisation's documents (only those of ``only_ids``, when given).

        ``keyset`` (``created_at``, ``id``) of the previous page's last row selects the rows
        after it; it is only valid with ``sort_by="created_at"``.
        """
        statement = select(Document).where(
            *_list_conditions(
                organization_id=organization_id,
                status=status,
                review_status=review_status,
                quality_state=quality_state,
                file_type=file_type,
                filename_query=filename_query,
                language=language,
                exclude_statuses=exclude_statuses,
            )
        )
        if only_ids is not None:
            statement = statement.where(Document.id.in_(list(only_ids)))

        sort_columns = {
            "created_at": Document.created_at,
            "updated_at": Document.updated_at,
            "filename": Document.filename,
            "status": Document.status,
        }
        sort_column = sort_columns.get(sort_by, Document.created_at)
        ordered = sort_column.asc() if sort_order == "asc" else sort_column.desc()
        if keyset is not None:
            if sort_by != "created_at":
                raise ValueError("keyset pagination requires sort_by='created_at'")
            statement = apply_keyset(
                statement,
                [Document.created_at, Document.id],
                [sort_order != "asc", True],
                keyset,
            )
        statement = statement.order_by(ordered, Document.id.desc()).offset(offset).limit(limit)

        result = await session.execute(statement)
        return list(result.scalars().all())

    async def count_documents(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        status: str | None = None,
        review_status: str | None = None,
        quality_state: str | None = None,
        file_type: str | None = None,
        filename_query: str | None = None,
        language: str | None = None,
        exclude_statuses: Sequence[str] | None = None,
    ) -> int:
        statement = select(func.count(Document.id)).where(
            *_list_conditions(
                organization_id=organization_id,
                status=status,
                review_status=review_status,
                quality_state=quality_state,
                file_type=file_type,
                filename_query=filename_query,
                language=language,
                exclude_statuses=exclude_statuses,
            )
        )
        result = await session.execute(statement)
        return int(result.scalar_one())

    async def list_access_rows(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        limit: int,
        status: str | None = None,
        review_status: str | None = None,
        quality_state: str | None = None,
        file_type: str | None = None,
        filename_query: str | None = None,
        language: str | None = None,
        exclude_statuses: Sequence[str] | None = None,
    ) -> list[DocumentAccessRow]:
        """The documents ``count_documents`` counts, with what an access check reads."""
        statement = (
            select(*ACCESS_COLUMNS)
            .where(
                *_list_conditions(
                    organization_id=organization_id,
                    status=status,
                    review_status=review_status,
                    quality_state=quality_state,
                    file_type=file_type,
                    filename_query=filename_query,
                    language=language,
                    exclude_statuses=exclude_statuses,
                )
            )
            .limit(limit)
        )
        return [DocumentAccessRow(*row) for row in (await session.execute(statement)).all()]

    async def update_document_dlp_result(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        status: str,
        dlp_scan_result: dict,
        error_message: str | None = None,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.status = status
        document.dlp_scan_result = dlp_scan_result
        if error_message is not None:
            document.error_message = error_message
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_ocr_config(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        ocr_languages_override: str | None,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.ocr_languages_override = ocr_languages_override
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_ocr_quality(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        ocr_quality_snapshot: dict,
        ocr_quality_status: str | None = None,
        ocr_avg_confidence: float | None = None,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.ocr_quality_snapshot = ocr_quality_snapshot
        if ocr_quality_status is not None:
            document.ocr_quality_status = ocr_quality_status
        if ocr_avg_confidence is not None:
            document.ocr_avg_confidence = ocr_avg_confidence
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_page_ocr_confidence(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        page_number: int,
        ocr_confidence: float,
    ) -> DocumentPage | None:
        result = await session.execute(
            select(DocumentPage).where(
                DocumentPage.document_id == document_id,
                DocumentPage.page_number == page_number,
            )
        )
        page = result.scalar_one_or_none()
        if page is None:
            return None
        page.ocr_confidence = ocr_confidence
        await session.flush()
        await session.refresh(page)
        return page

    async def update_document_pages_ocr_confidence_bulk(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        page_confidences: dict[int, float],
    ) -> int:
        """Bulk-update ocr_confidence on DocumentPage rows. Returns updated count."""
        if not page_confidences:
            return 0
        updated = 0
        result = await session.execute(
            select(DocumentPage).where(DocumentPage.document_id == document_id)
        )
        pages = {p.page_number: p for p in result.scalars().all()}
        for page_number, confidence in page_confidences.items():
            page = pages.get(page_number)
            if page is not None:
                page.ocr_confidence = confidence
                updated += 1
        await session.flush()
        return updated

    async def get_page_ocr_confidence_map(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
    ) -> dict[int, float]:
        """Return {page_number: ocr_confidence} for pages that have OCR confidence data."""
        result = await session.execute(
            select(DocumentPage.page_number, DocumentPage.ocr_confidence).where(
                DocumentPage.document_id == document_id,
                DocumentPage.ocr_confidence.isnot(None),
            )
        )
        return {row[0]: row[1] for row in result.all() if row[1] is not None}

    async def update_document_extraction_snapshot(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        extraction_snapshot: dict,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.extraction_snapshot = extraction_snapshot
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_embedding_metadata(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        embedding_provider_type: str,
        embedding_vector_dimension: int,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.embedding_provider_type = embedding_provider_type
        document.embedding_vector_dimension = embedding_vector_dimension
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_graph_status(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        graph_extraction_status: str,
        graph_extraction_run_id: UUID | None = None,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.graph_extraction_status = graph_extraction_status
        document.graph_extraction_run_id = graph_extraction_run_id
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_language(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        language: str | None,
        language_confidence: float | None,
        language_source: str,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.language = language
        document.language_confidence = language_confidence
        document.language_source = language_source
        await session.flush()
        await session.refresh(document)
        return document

    async def update_document_status(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        status: str,
        error_message: str | None = None,
        page_count: int | None = None,
        chunk_count: int | None = None,
        chunking_strategy: str | None = None,
        chunking_profile_version: str | None = None,
        chunking_config_snapshot: dict | None = None,
        clear_processing_claim: bool = False,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.status = status
        document.error_message = error_message
        if clear_processing_claim:
            document.processing_task_id = None
            document.processing_started_at = None
            document.processing_reap_count = 0
        if page_count is not None:
            document.page_count = page_count
        if chunk_count is not None:
            document.chunk_count = chunk_count
        if chunking_strategy is not None:
            document.chunking_strategy = chunking_strategy
        if chunking_profile_version is not None:
            document.chunking_profile_version = chunking_profile_version
        if chunking_config_snapshot is not None:
            document.chunking_config_snapshot = chunking_config_snapshot
        await session.flush()
        await session.refresh(document)
        return document

    async def create_document_page(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        page_number: int,
        text: str,
        char_count: int,
    ) -> DocumentPage:
        stmt = (
            pg_insert(DocumentPage)
            .values(
                id=uuid4(),
                document_id=document_id,
                page_number=page_number,
                text=text,
                char_count=char_count,
            )
            .on_conflict_do_update(
                constraint="uq_document_pages_document_id",
                set_={"text": text, "char_count": char_count, "updated_at": func.now()},
            )
        )
        await session.execute(stmt)
        result = await session.execute(
            select(DocumentPage).where(
                DocumentPage.document_id == document_id,
                DocumentPage.page_number == page_number,
            )
        )
        return result.scalar_one()

    async def delete_document_pages(self, session: AsyncSession, *, document_id: UUID) -> int:
        result = await session.execute(
            delete(DocumentPage).where(DocumentPage.document_id == document_id)
        )
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_document_pages(
        self, session: AsyncSession, *, document_id: UUID
    ) -> list[DocumentPage]:
        result = await session.execute(
            select(DocumentPage)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page_number.asc())
        )
        return list(result.scalars().all())

    async def create_document_chunk(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        chunk_index: int,
        text: str,
        token_count: int,
        embedding_model: str,
        index_version: str = "v1",
        page_number: int | None = None,
        qdrant_point_id: str | None = None,
        chunk_hash: str | None = None,
        section_path: str | None = None,
        language: str | None = None,
        source_start_offset: int | None = None,
        source_end_offset: int | None = None,
        parent_chunk_id: UUID | None = None,
        chunk_level: int | None = None,
        child_count: int | None = None,
        chunk_type: str = "text",
        table_metadata: dict | None = None,
        organization_id: UUID | None = None,
        fts_config: str | None = None,
    ) -> DocumentChunk:
        chunk = DocumentChunk(
            organization_id=organization_id,
            fts_config=fts_config,
            document_id=document_id,
            chunk_index=chunk_index,
            text=text,
            token_count=token_count,
            embedding_model=embedding_model,
            index_version=index_version,
            page_number=page_number,
            qdrant_point_id=qdrant_point_id,
            chunk_hash=chunk_hash,
            section_path=section_path,
            language=language,
            source_start_offset=source_start_offset,
            source_end_offset=source_end_offset,
            parent_chunk_id=parent_chunk_id,
            chunk_level=chunk_level,
            child_count=child_count,
            chunk_type=chunk_type,
            table_metadata=table_metadata,
        )
        if fts_config is not None and session.get_bind().dialect.name == "postgresql":
            # R06-09: language-aware vector, written in the INSERT itself.
            chunk.fts_vector = fts_vector_expression(fts_config, text)
        session.add(chunk)
        await session.flush()
        await session.refresh(chunk)
        return chunk

    async def delete_document_chunks(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        index_version: str | None = None,
    ) -> int:
        statement = delete(DocumentChunk).where(DocumentChunk.document_id == document_id)
        if index_version is not None:
            statement = statement.where(DocumentChunk.index_version == index_version)
        result = await session.execute(statement)
        return int(getattr(result, "rowcount", 0) or 0)

    async def list_document_chunks(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        index_version: str | None = None,
    ) -> list[DocumentChunk]:
        statement = select(DocumentChunk).where(DocumentChunk.document_id == document_id)
        if index_version is not None:
            statement = statement.where(DocumentChunk.index_version == index_version)
        result = await session.execute(statement.order_by(DocumentChunk.chunk_index.asc()))
        return list(result.scalars().all())

    async def get_document_chunk_by_id(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        chunk_id: UUID,
    ) -> DocumentChunk | None:
        result = await session.execute(
            select(DocumentChunk).where(
                DocumentChunk.id == chunk_id,
                DocumentChunk.document_id == document_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_document_chunks_paginated(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        limit: int = 20,
        offset: int = 0,
        index_version: str | None = None,
        chunk_id: UUID | None = None,
    ) -> list[DocumentChunk]:
        statement = select(DocumentChunk).where(DocumentChunk.document_id == document_id)
        if index_version is not None:
            statement = statement.where(DocumentChunk.index_version == index_version)
        if chunk_id is not None:
            statement = statement.where(DocumentChunk.id == chunk_id)
        statement = statement.order_by(DocumentChunk.chunk_index.asc()).offset(offset).limit(limit)
        result = await session.execute(statement)
        return list(result.scalars().all())

    async def get_chunks_table_metadata(
        self,
        session: AsyncSession,
        *,
        chunk_ids: list[UUID],
        organization_id: UUID,
    ) -> dict[UUID, dict]:
        """Return {chunk_id: table_metadata} for table chunks only.

        Scoped to organization_id for tenant isolation (via document ownership check).
        Only returns rows where chunk_type='table' and table_metadata is not NULL.
        """
        if not chunk_ids:
            return {}

        statement = (
            select(
                DocumentChunk.id.label("chunk_id"),
                DocumentChunk.table_metadata,
            )
            .join(Document, DocumentChunk.document_id == Document.id)
            .where(
                DocumentChunk.id.in_(chunk_ids),
                Document.organization_id == organization_id,
                DocumentChunk.chunk_type == "table",
                DocumentChunk.table_metadata.isnot(None),
            )
        )
        rows = (await session.execute(statement)).mappings().all()
        return {
            UUID(str(row["chunk_id"])): dict(row["table_metadata"])
            for row in rows
            if row["table_metadata"] is not None
        }

    async def count_document_chunks(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        index_version: str | None = None,
        chunk_id: UUID | None = None,
    ) -> int:
        statement = select(func.count(DocumentChunk.id)).where(
            DocumentChunk.document_id == document_id
        )
        if index_version is not None:
            statement = statement.where(DocumentChunk.index_version == index_version)
        if chunk_id is not None:
            statement = statement.where(DocumentChunk.id == chunk_id)
        result = await session.execute(statement)
        return int(result.scalar_one())

    async def count_document_chunks_for_documents(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        document_ids: list[UUID],
        index_version: str | None = None,
    ) -> dict[UUID, int]:
        """Chunk counts for many documents in one grouped query (R04-03).

        Counts only chunks of the organisation's documents; documents with no chunks are
        absent, so callers default to ``0`` as ``count_document_chunks`` would return.
        """
        if not document_ids:
            return {}
        statement = (
            select(DocumentChunk.document_id, func.count(DocumentChunk.id))
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(
                DocumentChunk.document_id.in_(document_ids),
                Document.organization_id == organization_id,
            )
            .group_by(DocumentChunk.document_id)
        )
        if index_version is not None:
            statement = statement.where(DocumentChunk.index_version == index_version)
        result = await session.execute(statement)
        return {row[0]: int(row[1]) for row in result.all()}

    async def set_deletion_requested_at(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        deletion_requested_at: datetime,
    ) -> None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is not None:
            document.deletion_requested_at = deletion_requested_at
            await session.flush()

    async def list_documents_for_deletion_admin(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        statuses: list[str] | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> tuple[list[Document], int]:
        deletion_statuses = statuses or [
            DocumentStatus.delete_requested.value,
            DocumentStatus.deleting.value,
            DocumentStatus.retained_by_policy.value,
        ]
        base_filter = Document.organization_id == organization_id
        status_filter = or_(*[Document.status == s for s in deletion_statuses])

        count_result = await session.execute(
            select(func.count(Document.id)).where(base_filter, status_filter)
        )
        total = int(count_result.scalar_one())

        items_result = await session.execute(
            select(Document)
            .where(base_filter, status_filter)
            .order_by(
                Document.deletion_requested_at.desc().nulls_last(), Document.updated_at.desc()
            )
            .limit(limit)
            .offset(offset)
        )
        return list(items_result.scalars().all()), total

    async def update_document_trust_status(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        trust_status: str,
        review_status: str | None = None,
        review_owner_id: UUID | None = None,
        review_due_date: date | None = None,
        expiry_date: date | None = None,
        trust_level: str | None = None,
        quality_state: str | None = None,
        quality_notes: str | None = None,
        version_label: str | None = None,
        review_date: date | None = None,
        effective_date: date | None = None,
        stale_after_days: int | None = None,
        superseded_by_document_id: UUID | None = None,
        trusted_at: datetime | None = None,
        trusted_by_id: UUID | None = None,
    ) -> Document | None:
        result = await session.execute(select(Document).where(Document.id == document_id))
        document = result.scalar_one_or_none()
        if document is None:
            return None
        document.trust_status = trust_status
        if review_status is not None:
            document.review_status = review_status
        if review_owner_id is not None:
            document.review_owner_id = review_owner_id
        if review_due_date is not None:
            document.review_due_date = review_due_date
        if expiry_date is not None:
            document.expiry_date = expiry_date
        if trust_level is not None:
            document.trust_level = trust_level
        if quality_state is not None:
            document.quality_state = quality_state
        if quality_notes is not None:
            document.quality_notes = quality_notes
        if version_label is not None:
            document.version_label = version_label
        if review_date is not None:
            document.review_date = review_date
        if effective_date is not None:
            document.effective_date = effective_date
        if stale_after_days is not None:
            document.stale_after_days = stale_after_days
        if superseded_by_document_id is not None:
            document.superseded_by_document_id = superseded_by_document_id
        if trusted_at is not None:
            document.trusted_at = trusted_at
        if trusted_by_id is not None:
            document.trusted_by_id = trusted_by_id
        await session.flush()
        await session.refresh(document)
        affected = [document.id]
        if document.superseded_by_document_id is not None:
            affected.append(document.superseded_by_document_id)
        await request_relation_sync(session, affected, reason="trust_status")
        return document

    async def get_documents_by_ids(
        self,
        session: AsyncSession,
        *,
        document_ids: list[UUID],
        organization_id: UUID,
    ) -> list[Document]:
        """Fetch the organisation's documents matching ``document_ids`` in one query."""
        if not document_ids:
            return []
        result = await session.execute(
            select(Document).where(
                Document.id.in_(document_ids),
                Document.organization_id == organization_id,
            )
        )
        return list(result.scalars().all())

    async def get_documents_by_ids_for_trust(
        self,
        session: AsyncSession,
        *,
        document_ids: list[UUID],
        organization_id: UUID,
    ) -> list[Document]:
        """Fetch minimal trust-related fields for a list of document IDs."""
        return await self.get_documents_by_ids(
            session, document_ids=document_ids, organization_id=organization_id
        )

    async def get_document_chunk_token_distribution(
        self,
        session: AsyncSession,
        *,
        document_id: UUID,
        index_version: str | None = None,
    ) -> dict[str, int | float] | None:
        statement = select(
            func.min(DocumentChunk.token_count),
            func.max(DocumentChunk.token_count),
            func.avg(DocumentChunk.token_count),
            func.sum(DocumentChunk.token_count),
        ).where(DocumentChunk.document_id == document_id)
        if index_version is not None:
            statement = statement.where(DocumentChunk.index_version == index_version)

        result = await session.execute(statement)
        min_tokens, max_tokens, avg_tokens, total_tokens = result.one()
        if min_tokens is None or max_tokens is None or avg_tokens is None or total_tokens is None:
            return None

        return {
            "min_tokens": int(cast(Any, min_tokens)),
            "max_tokens": int(cast(Any, max_tokens)),
            "avg_tokens": round(float(cast(Any, avg_tokens)), 1),
            "total_tokens": int(cast(Any, total_tokens)),
        }

    async def count_org_documents_summary(
        self, session: AsyncSession, *, organization_id: UUID
    ) -> tuple[int, int, int]:
        """Return (non-deleted docs, indexed docs, chunks in indexed docs) in one query."""
        indexed = Document.status == DocumentStatus.indexed.value
        stmt = select(
            func.count(Document.id).filter(Document.status != DocumentStatus.deleted.value),
            func.count(Document.id).filter(indexed),
            func.coalesce(func.sum(Document.chunk_count).filter(indexed), 0),
        ).where(Document.organization_id == organization_id)
        row = (await session.execute(stmt)).one()
        return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)
