"""Persistence of per-organization embedding generations (1.1.0, R11-08).

Both tables are tenant tables under the strict row-level security policy, so every function
here runs in a session bound to the organization, and every query also filters on
``organization_id``. ``organizations_with_own_index`` is the one cross-tenant read: the
platform build and verify (``generations``) use it in ``maintenance_session()`` to leave
organizations with their own active index out of the platform index.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.document import Document
from app.models.enums import DocumentStatus
from app.models.org_embedding_generation import (
    OrgEmbeddingGeneration,
    OrgEmbeddingGenerationDocument,
)

# States whose collection may still hold the organization's points: a failed (superseded or
# broken) build may have written some before it stopped. ``dropped`` rows hold none.
LIVE_STATES = ("building", "active", "retired", "failed")


def organizations_with_own_index() -> Select[Any]:
    """Organizations whose queries use their own active generation, not the platform."""
    return select(OrgEmbeddingGeneration.organization_id).where(
        OrgEmbeddingGeneration.state == "active"
    )


async def list_for_org(
    session: AsyncSession, *, organization_id: UUID
) -> list[OrgEmbeddingGeneration]:
    rows = await session.execute(
        select(OrgEmbeddingGeneration)
        .where(OrgEmbeddingGeneration.organization_id == organization_id)
        .order_by(OrgEmbeddingGeneration.generation)
    )
    return list(rows.scalars())


async def get_for_org(
    session: AsyncSession, *, organization_id: UUID, generation_id: UUID
) -> OrgEmbeddingGeneration | None:
    row = await session.execute(
        select(OrgEmbeddingGeneration).where(
            OrgEmbeddingGeneration.organization_id == organization_id,
            OrgEmbeddingGeneration.id == generation_id,
        )
    )
    return row.scalar_one_or_none()


async def create(
    session: AsyncSession,
    *,
    organization_id: UUID,
    generation: int,
    embedding_provider: str,
    embedding_model: str,
    vector_size: int,
    collection_name: str,
    requested_by_id: UUID | None,
    documents_total: int,
) -> OrgEmbeddingGeneration:
    row = OrgEmbeddingGeneration(
        organization_id=organization_id,
        generation=generation,
        embedding_provider=embedding_provider,
        embedding_model=embedding_model,
        vector_size=vector_size,
        collection_name=collection_name,
        state="building",
        documents_total=documents_total,
        documents_done=0,
        requested_by_id=requested_by_id,
    )
    session.add(row)
    await session.flush()
    return row


async def count_indexed_documents(session: AsyncSession, *, organization_id: UUID) -> int:
    statement = select(func.count(Document.id)).where(
        Document.organization_id == organization_id,
        Document.status == DocumentStatus.indexed.value,
    )
    return int((await session.execute(statement)).scalar_one() or 0)


async def count_done(session: AsyncSession, *, organization_id: UUID, generation_id: UUID) -> int:
    """Indexed documents of the organization the generation already holds."""
    statement = (
        select(func.count(OrgEmbeddingGenerationDocument.id))
        .join(Document, Document.id == OrgEmbeddingGenerationDocument.document_id)
        .where(
            OrgEmbeddingGenerationDocument.organization_id == organization_id,
            OrgEmbeddingGenerationDocument.generation_id == generation_id,
            Document.organization_id == organization_id,
            Document.status == DocumentStatus.indexed.value,
        )
    )
    return int((await session.execute(statement)).scalar_one() or 0)


async def pending_documents(
    session: AsyncSession, *, organization_id: UUID, generation_id: UUID, limit: int
) -> list[Any]:
    """Indexed documents of the organization the generation does not hold yet, by id."""
    done = select(OrgEmbeddingGenerationDocument.document_id).where(
        OrgEmbeddingGenerationDocument.organization_id == organization_id,
        OrgEmbeddingGenerationDocument.generation_id == generation_id,
    )
    statement = (
        select(
            Document.organization_id,
            Document.id,
            Document.uploaded_by_user_id,
            Document.filename,
            Document.file_type,
            Document.chunking_strategy,
            Document.chunking_profile_version,
        )
        .where(
            Document.organization_id == organization_id,
            Document.status == DocumentStatus.indexed.value,
            Document.id.not_in(done),
        )
        .order_by(Document.id)
        .limit(limit)
    )
    return list((await session.execute(statement)).all())


async def record_document(
    session: AsyncSession,
    *,
    organization_id: UUID,
    generation_id: UUID,
    document_id: UUID,
    point_count: int,
) -> None:
    """Insert or update the generation's row for the document (idempotent)."""
    existing = (
        await session.execute(
            select(OrgEmbeddingGenerationDocument).where(
                OrgEmbeddingGenerationDocument.organization_id == organization_id,
                OrgEmbeddingGenerationDocument.generation_id == generation_id,
                OrgEmbeddingGenerationDocument.document_id == document_id,
            )
        )
    ).scalar_one_or_none()
    if existing is None:
        session.add(
            OrgEmbeddingGenerationDocument(
                generation_id=generation_id,
                organization_id=organization_id,
                document_id=document_id,
                point_count=point_count,
            )
        )
    else:
        existing.point_count = point_count
        existing.indexed_at = func.now()
    await session.flush()


async def forget_document(
    session: AsyncSession, *, organization_id: UUID, generation_id: UUID, document_id: UUID
) -> int:
    """Drop the generation's row for a document that was ingested again (the build redoes
    it with the new chunk rows); returns the rows deleted."""
    result = await session.execute(
        delete(OrgEmbeddingGenerationDocument).where(
            OrgEmbeddingGenerationDocument.organization_id == organization_id,
            OrgEmbeddingGenerationDocument.generation_id == generation_id,
            OrgEmbeddingGenerationDocument.document_id == document_id,
        )
    )
    return int(getattr(result, "rowcount", 0) or 0)
