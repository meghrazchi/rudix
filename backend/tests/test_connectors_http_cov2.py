# ruff: noqa: I001
from tests.cov_http3_support import seed_principal

from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRegistration,
)
from app.domains.connectors.services.connector_service import ConnectorPlatformService
from app.domains.connectors.services.oauth_lifecycle import ConnectorOAuthLifecycleService
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.interfaces.http import connectors as connectors_http
from app.models.connector import ExternalSource
from app.models.enums import ConnectorAuthType, OrganizationRole

pytest_plugins = ["tests.cov_http3_support"]

BASE = "/api/v1/connectors"
PROVIDER_KEY = "cov2-static-provider"


@pytest.fixture
def static_provider(monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.setitem(
        default_provider_registry._providers,
        PROVIDER_KEY,
        ProviderRegistration(
            key=PROVIDER_KEY,
            display_name="Static Provider",
            capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.none),
        ),
    )
    return PROVIDER_KEY


@pytest.fixture(autouse=True)
def _platform_on(monkeypatch: pytest.MonkeyPatch) -> None:
    import app.domains.connectors.services.connector_service as svc

    monkeypatch.setattr(svc, "is_connector_platform_enabled", lambda: True)


def test_service_factories() -> None:
    assert isinstance(connectors_http._service(), ConnectorOAuthLifecycleService)
    assert isinstance(connectors_http._platform_service(), ConnectorPlatformService)


def test_principal_helpers_reject_missing_or_malformed_context() -> None:
    org, user = uuid4(), uuid4()
    assert connectors_http._org_id(SimpleNamespace(organization_id=str(org))) == org  # type: ignore[arg-type]
    assert connectors_http._user_id(SimpleNamespace(user_id=str(user))) == user  # type: ignore[arg-type]
    for bad_org, detail in (
        (None, "No active organization context for principal"),
        ("x", "Principal organization context is invalid"),
    ):
        with pytest.raises(HTTPException) as exc:
            connectors_http._org_id(SimpleNamespace(organization_id=bad_org))  # type: ignore[arg-type]
        assert (exc.value.status_code, exc.value.detail) == (403, detail)
    with pytest.raises(HTTPException) as exc:
        connectors_http._user_id(SimpleNamespace(user_id="x"))  # type: ignore[arg-type]
    assert (exc.value.status_code, exc.value.detail) == (403, "Principal user context is invalid")


def test_connection_summary_requires_a_loaded_provider() -> None:
    with pytest.raises(HTTPException) as exc:
        connectors_http._connection_summary_response(
            SimpleNamespace(provider=None),  # type: ignore[arg-type]
            indexed_document_count=0,
        )
    assert exc.value.status_code == 500
    assert exc.value.detail == "Connector provider is not loaded"


@pytest.mark.asyncio
async def test_create_connection_rejects_unknown_and_oauth_providers(
    cov_client: AsyncClient, db_session: AsyncSession
) -> None:
    _, _, headers = await seed_principal(db_session, OrganizationRole.admin)
    unknown = await cov_client.post(
        f"{BASE}/connections",
        headers=headers,
        json={"provider_key": "no-such-provider", "display_name": "X"},
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == "Provider not found: 'no-such-provider'"
    oauth = await cov_client.post(
        f"{BASE}/connections",
        headers=headers,
        json={"provider_key": "confluence", "display_name": "X"},
    )
    assert oauth.status_code == 400
    assert oauth.json()["detail"] == "OAuth providers must use the OAuth connect flow"


@pytest.mark.asyncio
async def test_create_connection_adds_default_sync_job_once_and_lists_source_snapshots(
    cov_client: AsyncClient, db_session: AsyncSession, static_provider: str
) -> None:
    user, org, headers = await seed_principal(db_session, OrganizationRole.admin)
    created = await cov_client.post(
        f"{BASE}/connections",
        headers=headers,
        json={"provider_key": static_provider, "display_name": "Wiki"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["provider_key"] == static_provider
    assert body["sync_job_count"] == 1
    assert body["indexed_document_count"] == 0
    connection_id = body["id"]

    from uuid import UUID

    # a second call must not add another default job
    await connectors_http._ensure_default_sync_job(
        db_session,
        organization_id=org.id,
        connection_id=UUID(connection_id),
        display_name="Wiki",
        user_id=user.id,
    )
    await db_session.commit()
    jobs = await connectors_http.ConnectorSyncEngine().list_sync_jobs(
        db_session, organization_id=org.id, connection_id=UUID(connection_id)
    )
    assert [job.name for job in jobs] == ["Wiki — default sync"]

    db_session.add(
        ExternalSource(
            organization_id=org.id,
            connection_id=UUID(connection_id),
            provider_source_id="space-1",
            source_type="space",
            name="Engineering",
            permissions_json={"visibility": "org"},
        )
    )
    await db_session.commit()
    snapshots = connectors_http._source_permission_snapshots(
        (await connectors_http._load_connections(db_session, organization_id=org.id))[0]
    )
    assert [(s.provider_source_id, s.name) for s in snapshots] == [("space-1", "Engineering")]
    assert (
        await connectors_http._connection_indexed_document_count(
            db_session, organization_id=org.id, connection_id=UUID(connection_id)
        )
        == 0
    )
