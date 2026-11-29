from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.connectors import (
    NormalizedExternalItem,
    ProviderCapabilities,
    ProviderRegistration,
)
from app.models.connector import ConnectorConnection
from app.models.document import Document
from app.models.enums import ConnectorAuthType, SyncConflictType
from app.models.organization import Organization

HASH = "c" * 64


async def _setup(db: AsyncSession) -> tuple[ConnectorRepository, Organization, ConnectorConnection]:
    repo = ConnectorRepository()
    org = Organization(name="Conn Org", slug=f"conn-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    provider = await repo.upsert_provider(
        db,
        registration=ProviderRegistration(
            key="repo_cov",
            display_name="Repo Cov",
            capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.none),
        ),
    )
    connection = await repo.create_connection(
        db, organization_id=org.id, provider_id=provider.id, display_name=" Conn "
    )
    return repo, org, connection


def _item(org: Organization, connection_id: object | None, **kw: object) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=org.id,
        provider_key="repo_cov",
        provider_item_id="item-1",
        item_type="cloud_file",
        title="Doc",
        source_url="https://example.test/doc",
        content_hash=HASH,
        updated_at=datetime.now(UTC),
        sync_version=1,
        connection_id=connection_id,  # type: ignore[arg-type]
        **kw,  # type: ignore[arg-type]
    )


@pytest.mark.asyncio
async def test_upsert_external_item_requires_connection_and_is_fetchable_per_org(
    db_session: AsyncSession,
) -> None:
    repo, org, connection = await _setup(db_session)
    with pytest.raises(ValueError, match="connection_id is required"):
        await repo.upsert_external_item(db_session, item=_item(org, None))

    stored = await repo.upsert_external_item(db_session, item=_item(org, connection.id))
    fetched = await repo.get_external_item(
        db_session, organization_id=org.id, external_item_id=stored.id
    )
    assert fetched is not None
    assert fetched.provider_item_id == "item-1"
    # another organization cannot read the item
    assert (
        await repo.get_external_item(
            db_session, organization_id=uuid4(), external_item_id=stored.id
        )
        is None
    )


@pytest.mark.asyncio
async def test_sync_run_result_source_document_and_reference_lifecycle(
    db_session: AsyncSession,
) -> None:
    repo, org, connection = await _setup(db_session)
    stored = await repo.upsert_external_item(db_session, item=_item(org, connection.id))
    doc = Document(
        id=uuid4(),
        organization_id=org.id,
        filename="a.pdf",
        original_filename="a.pdf",
        file_size=1,
        mime_type="application/pdf",
        status="indexed",
        storage_path="p/a.pdf",
    )
    db_session.add(doc)
    await db_session.flush()

    job = await repo.create_sync_job(
        db_session, organization_id=org.id, connection_id=connection.id, name=" nightly "
    )
    run = await repo.create_sync_run(
        db_session,
        organization_id=org.id,
        sync_job_id=job.id,
        connection_id=connection.id,
        sync_version=1,
    )
    assert run.status == "queued"
    finished = datetime.now(UTC)
    updated = await repo.update_sync_run_result(
        db_session,
        sync_run=run,
        status="failed",
        completed_at=finished,
        items_seen=5,
        items_upserted=3,
        items_deleted=1,
        error_message="boom",
        error_details={"code": "x"},
    )
    assert (updated.status, updated.items_seen, updated.items_upserted) == ("failed", 5, 3)
    assert updated.items_deleted == 1
    assert updated.cursor_after_json == {}
    assert (updated.error_message, updated.error_details_json) == ("boom", {"code": "x"})
    assert updated.completed_at is not None

    source_doc = await repo.link_source_document(
        db_session,
        organization_id=org.id,
        external_item_id=stored.id,
        document_id=doc.id,
        content_hash=HASH,
        sync_version=1,
        sync_run_id=run.id,
    )
    assert source_doc.document_id == doc.id

    created = await repo.upsert_source_reference(
        db_session,
        organization_id=org.id,
        source_document_id=source_doc.id,
        external_item_id=stored.id,
        document_id=doc.id,
        reference_type="page",
        source_url="https://example.test/v1",
        title="v1",
        locator={"page": 1},
    )
    again = await repo.upsert_source_reference(
        db_session,
        organization_id=org.id,
        source_document_id=source_doc.id,
        external_item_id=stored.id,
        document_id=doc.id,
        reference_type="page",
        source_url="https://example.test/v2",
        title="v2",
        metadata={"k": "v"},
    )
    assert again.id == created.id
    assert (again.source_url, again.title) == ("https://example.test/v2", "v2")
    assert again.locator_json == {}
    assert again.metadata_json == {"k": "v"}


@pytest.mark.asyncio
async def test_get_conflict_is_organization_scoped(db_session: AsyncSession) -> None:
    repo, org, connection = await _setup(db_session)
    conflict = await repo.record_conflict(
        db_session,
        organization_id=org.id,
        connection_id=connection.id,
        provider_item_id="item-1",
        conflict_type=SyncConflictType.renamed,
        conflict_detail={},
    )
    found = await repo.get_conflict(db_session, organization_id=org.id, conflict_id=conflict.id)
    assert found is not None
    assert found.id == conflict.id
    assert (
        await repo.get_conflict(db_session, organization_id=uuid4(), conflict_id=conflict.id)
        is None
    )
