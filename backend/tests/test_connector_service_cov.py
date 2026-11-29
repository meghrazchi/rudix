from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ConnectorRolloutStage, settings
from app.core.settings.enums import Environment
from app.domains.connectors.services import connector_service as mod
from app.domains.connectors.services.connector_service import (
    ConnectorBoundaryError,
    ConnectorPlatformDisabledError,
    ConnectorPlatformService,
)
from app.domains.documents.repositories.documents import DocumentRepository
from app.models.collection import Collection
from app.models.organization import Organization
from app.models.user import User


def test_rollout_stage_gating(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "feature_enable_connectors", False)
    monkeypatch.setattr(settings, "connector_rollout_stage", ConnectorRolloutStage.all)
    assert mod.is_connector_platform_enabled() is False
    with pytest.raises(ConnectorPlatformDisabledError, match="disabled for this deployment"):
        mod.ensure_connector_platform_enabled()

    monkeypatch.setattr(settings, "feature_enable_connectors", True)
    assert mod.is_connector_platform_enabled() is True
    mod.ensure_connector_platform_enabled()

    monkeypatch.setattr(settings, "connector_rollout_stage", ConnectorRolloutStage.off)
    assert mod.is_connector_platform_enabled() is False

    monkeypatch.setattr(settings, "connector_rollout_stage", ConnectorRolloutStage.staging)
    monkeypatch.setattr(settings, "environment", Environment.staging)
    assert mod.is_connector_platform_enabled() is True
    monkeypatch.setattr(settings, "environment", Environment.production)
    assert mod.is_connector_platform_enabled() is False


def test_disabled_error_is_a_boundary_error() -> None:
    assert issubclass(ConnectorPlatformDisabledError, ConnectorBoundaryError)
    assert issubclass(ConnectorBoundaryError, ValueError)


async def _org_with_user(db: AsyncSession) -> tuple[Organization, User]:
    org = Organization(name="CS", slug=f"cs-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"cs-{uuid4()}", email=f"{uuid4().hex[:6]}@c.test"
    )
    db.add(user)
    await db.flush()
    return org, user


@pytest.mark.asyncio
async def test_boundary_lookups_are_organization_scoped(db_session: AsyncSession) -> None:
    svc = ConnectorPlatformService()
    org_a, user_a = await _org_with_user(db_session)
    org_b, _ = await _org_with_user(db_session)

    live = Collection(organization_id=org_a.id, name="Live", slug=f"l-{uuid4().hex[:6]}")
    archived = Collection(
        organization_id=org_a.id, name="Old", slug=f"o-{uuid4().hex[:6]}", is_archived=True
    )
    db_session.add_all([live, archived])
    await db_session.flush()

    assert (await svc.require_collection(db_session, org_a.id, live.id)).id == live.id
    for org_id, collection_id in (
        (org_b.id, live.id),  # other organization
        (org_a.id, archived.id),  # archived collections are not selectable
        (org_a.id, uuid4()),
    ):
        with pytest.raises(ConnectorBoundaryError, match="collection not found"):
            await svc.require_collection(db_session, org_id, collection_id)

    document = await DocumentRepository().create_document(
        db_session,
        organization_id=org_a.id,
        uploaded_by_user_id=user_a.id,
        filename="a.pdf",
        file_type="pdf",
        storage_bucket="documents",
        storage_object_key=f"seed/{uuid4()}.pdf",
        status="indexed",
    )
    assert (await svc.require_document(db_session, org_a.id, document.id)).id == document.id
    with pytest.raises(ConnectorBoundaryError, match="document not found"):
        await svc.require_document(db_session, org_b.id, document.id)

    with pytest.raises(ConnectorBoundaryError, match="connection not found"):
        await svc.require_connection(db_session, org_a.id, uuid4())
    with pytest.raises(ConnectorBoundaryError, match="external source not found"):
        await svc.require_external_source(db_session, org_a.id, uuid4())


@pytest.mark.asyncio
async def test_create_connection_validates_collection_and_redacts_secrets(
    db_session: AsyncSession,
) -> None:
    svc = ConnectorPlatformService()
    org_a, user = await _org_with_user(db_session)
    org_b, _ = await _org_with_user(db_session)
    foreign = Collection(organization_id=org_b.id, name="Theirs", slug=f"t-{uuid4().hex[:6]}")
    db_session.add(foreign)
    await db_session.flush()

    with pytest.raises(ConnectorBoundaryError, match="collection not found"):
        await svc.create_connection(
            db_session,
            organization_id=org_a.id,
            provider_key="notion",
            display_name="X",
            collection_id=foreign.id,
        )

    connection = await svc.create_connection(
        db_session,
        organization_id=org_a.id,
        provider_key="notion",
        display_name="Wiki",
        created_by_user_id=user.id,
        auth_config={"access_token": "super-secret", "workspace": "w1"},
    )
    assert connection.organization_id == org_a.id and connection.provider.key == "notion"
    assert connection.auth_config_json["workspace"] == "w1"
    assert "super-secret" not in str(connection.auth_config_json)

    source = await svc.create_external_source(
        db_session,
        organization_id=org_a.id,
        connection_id=connection.id,
        provider_source_id="page-1",
        source_type="page",
        name="Root page",
    )
    assert source.connection_id == connection.id and source.organization_id == org_a.id
    with pytest.raises(ConnectorBoundaryError, match="connection not found"):
        await svc.create_external_source(
            db_session,
            organization_id=org_b.id,
            connection_id=connection.id,
            provider_source_id="p",
            source_type="page",
            name="Cross-org",
        )
