"""Coverage round 2: ConnectorPlatformService registration, item moves and linking."""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from test_connectors_f238 import _create_two_org_context, _normalized_item

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRegistration,
)
from app.domains.connectors.services.connector_service import (
    ConnectorBoundaryError,
    ConnectorPlatformService,
)
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.models.enums import ConnectorAuthType, ExternalItemVisibility
from app.models.usage import AuditLog


@pytest.mark.asyncio
async def test_register_provider_registers_once_and_persists(db_session: AsyncSession) -> None:
    registry = ProviderRegistry()
    service = ConnectorPlatformService(provider_registry=registry)
    registration = ProviderRegistration(
        key=f"cov2-{uuid4().hex[:6]}",
        display_name="Cov Two",
        capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.api_token),
    )
    provider = await service.register_provider(db_session, registration=registration)
    assert registry.get(registration.key) is registration
    assert provider.key == registration.key
    # A second registration of the same key is idempotent (no "already registered" error).
    again = await service.register_provider(db_session, registration=registration)
    assert again.id == provider.id


@pytest.mark.asyncio
async def test_upsert_external_item_boundaries_and_change_audit(
    db_session: AsyncSession,
) -> None:
    ctx = await _create_two_org_context(db_session)
    service = ConnectorPlatformService()
    org = ctx.org_one_id
    connection = await service.create_connection(
        db_session, organization_id=org, provider_key="confluence", display_name="C1"
    )
    other = await service.create_connection(
        db_session, organization_id=org, provider_key="confluence", display_name="C2"
    )
    source_a = await service.create_external_source(
        db_session,
        organization_id=org,
        connection_id=connection.id,
        provider_source_id="sa",
        source_type="space",
        name="A",
    )
    source_b = await service.create_external_source(
        db_session,
        organization_id=org,
        connection_id=connection.id,
        provider_source_id="sb",
        source_type="space",
        name="B",
    )
    foreign_source = await service.create_external_source(
        db_session,
        organization_id=org,
        connection_id=other.id,
        provider_source_id="sx",
        source_type="space",
        name="X",
    )

    with pytest.raises(ConnectorBoundaryError, match="requires a connector connection"):
        await service.upsert_external_item(
            db_session, organization_id=org, item=_normalized_item(organization_id=org)
        )
    with pytest.raises(ConnectorBoundaryError, match="does not belong to connector connection"):
        await service.upsert_external_item(
            db_session,
            organization_id=org,
            item=_normalized_item(
                organization_id=org,
                connection_id=connection.id,
                external_source_id=foreign_source.id,
            ),
        )

    first = await service.upsert_external_item(
        db_session,
        organization_id=org,
        item=_normalized_item(
            organization_id=org,
            connection_id=connection.id,
            external_source_id=source_a.id,
            collection_id=ctx.collection_one_id,
            visibility=ExternalItemVisibility.collection,
        ),
    )
    first.deleted_at = datetime.now(UTC)
    await db_session.flush()

    moved = _normalized_item(
        organization_id=org,
        connection_id=connection.id,
        external_source_id=source_b.id,
        visibility=ExternalItemVisibility.org_wide,
        content_hash="c" * 64,
        sync_version=2,
    ).model_copy(update={"acl_hash": "acl-2"})
    second = await service.upsert_external_item(db_session, organization_id=org, item=moved)
    assert second.id == first.id
    assert second.external_source_id == source_b.id and second.collection_id is None

    logs = (
        (await db_session.execute(select(AuditLog).where(AuditLog.organization_id == org)))
        .scalars()
        .all()
    )
    changed = [
        log.metadata_json["changed_fields"]
        for log in logs
        if (log.metadata_json or {}).get("changed_fields")
    ]
    assert changed
    assert set(changed[-1]) >= {
        "external_source_id",
        "collection_id",
        "visibility",
        "acl_hash",
        "deleted_at",
    }


@pytest.mark.asyncio
async def test_link_source_document_requires_known_item(db_session: AsyncSession) -> None:
    ctx = await _create_two_org_context(db_session)
    service = ConnectorPlatformService()
    with pytest.raises(ConnectorBoundaryError, match="external item not found"):
        await service.link_source_document(
            db_session,
            organization_id=ctx.org_one_id,
            external_item_id=uuid4(),
            document_id=uuid4(),
            content_hash="a" * 64,
            sync_version=1,
        )


@pytest.mark.asyncio
async def test_link_source_document_inherits_item_collection(db_session: AsyncSession) -> None:
    from app.domains.documents.repositories.documents import DocumentRepository
    from app.models.user import User

    ctx = await _create_two_org_context(db_session)
    org = ctx.org_one_id
    service = ConnectorPlatformService()
    connection = await service.create_connection(
        db_session, organization_id=org, provider_key="confluence", display_name="L"
    )
    item = await service.upsert_external_item(
        db_session,
        organization_id=org,
        item=_normalized_item(
            organization_id=org,
            connection_id=connection.id,
            collection_id=ctx.collection_one_id,
            visibility=ExternalItemVisibility.collection,
        ),
    )
    users = await db_session.execute(select(User).where(User.organization_id == org))
    user = users.scalars().first()
    assert user is not None
    document = await DocumentRepository().create_document(
        db_session,
        organization_id=org,
        uploaded_by_user_id=user.id,
        filename="a.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4()}.pdf",
        status="indexed",
    )
    link = await service.link_source_document(
        db_session,
        organization_id=org,
        external_item_id=item.id,
        document_id=document.id,
        content_hash="a" * 64,
        sync_version=1,
    )
    assert link.document_id == document.id
    assert link.collection_id == ctx.collection_one_id
