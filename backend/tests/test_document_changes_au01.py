"""Truthful changes (AU-01): one version per content, and the time it was indexed."""

from __future__ import annotations

from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_connector_ingestion_bridge_f245 import _bridge, _ingest, _make_bridge_context

from app.domains.documents.services.version_service import (
    get_document_versions,
    record_version_indexed,
)
from app.models.document import Document
from app.models.document_version import DocumentVersion

pytestmark = [pytest.mark.asyncio, pytest.mark.both_dialects]


async def _indexed(session: AsyncSession, document: Document) -> None:
    await record_version_indexed(
        session,
        document=document,
        chunk_count=3,
        embedding_model="fake-embedding",
        embedding_vector_dimension=8,
        index_version="v1",
    )


async def _versions(session: AsyncSession, document_id: UUID) -> list[DocumentVersion]:
    rows = await session.execute(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == document_id)
        .order_by(DocumentVersion.version_number)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars().all())


async def test_a_synced_item_gets_one_version_per_content(db_session: AsyncSession) -> None:
    ctx = await _make_bridge_context(db_session)
    first = await _ingest(db_session, ctx, _bridge(), content=b"%PDF-1.7\none")
    assert first.document_id is not None
    # The same bytes again (a repeated or retried sync) add nothing.
    await _ingest(db_session, ctx, _bridge(), content=b"%PDF-1.7\none")
    assert len(await _versions(db_session, first.document_id)) == 1

    second = await _ingest(db_session, ctx, _bridge(), content=b"%PDF-1.7\ntwo")
    versions = await _versions(db_session, first.document_id)
    assert second.document_id == first.document_id
    assert [v.content_hash for v in versions] == [first.checksum, second.checksum]
    assert [v.is_current for v in versions] == [False, True]
    assert {v.change_reason for v in versions} == {"connector_sync"}


async def test_indexed_time_is_written_once(db_session: AsyncSession) -> None:
    ctx = await _make_bridge_context(db_session)
    result = await _ingest(db_session, ctx, _bridge())
    document = await db_session.get(Document, result.document_id)
    assert document is not None
    await _indexed(db_session, document)
    (version,) = await _versions(db_session, document.id)
    written = version.indexed_at
    assert written is not None and version.index_version == "v1" and version.chunk_count == 3
    await _indexed(db_session, document)
    (again,) = await _versions(db_session, document.id)
    assert again.indexed_at == written


@pytest.mark.parametrize(
    ("source", "reason"), [("connector", "connector_sync"), ("upload", "initial_upload")]
)
async def test_a_document_without_versions_gets_its_first_one(
    db_session: AsyncSession, source: str, reason: str
) -> None:
    ctx = await _make_bridge_context(db_session)
    document = Document(
        organization_id=ctx.org_id,
        uploaded_by_user_id=ctx.user_id,
        filename="old.pdf",
        file_type="pdf",
        status="indexed",
        checksum="c" * 64,
        ingestion_source=source,
    )
    db_session.add(document)
    await db_session.flush()
    await _indexed(db_session, document)
    (version,) = await get_document_versions(
        db_session, document_id=document.id, organization_id=ctx.org_id
    )
    assert version.change_reason == reason and version.indexed_at is not None
    assert document.current_version_id == version.id
