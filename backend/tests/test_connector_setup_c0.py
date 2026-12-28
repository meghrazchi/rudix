"""Setup after signing in: few questions, defaults for the rest, one organization only (C0c)."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.domains.connectors.schemas.credentials import (
    ApiTokenCredentialPayload,
    OAuthCredentialPayload,
)
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services.credential_vault import (
    ConnectorCredentialError,
    ConnectorCredentialVault,
)
from app.domains.connectors.services.oauth_lifecycle import OAuthLifecycleError
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    SourcePage,
    SyncAdapterRegistry,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    default_provider_registry,
)
from app.domains.connectors.services.setup_schema import (
    SettingsError,
    checked_changes,
    missing_settings,
)
from app.interfaces.http import connector_setup, connector_sync, connectors
from app.models.connector import ConnectorConnection, ConnectorPermissionReview
from app.models.connector_credential import ConnectorCredential
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun
from app.models.enums import ConnectorAuthType, OrganizationRole
from app.models.usage import AuditLog
from tests.connector_sync_support import PROVIDER_KEY, Tenant, seed_tenant
from tests.cov_http3_support import cov_client, seed_principal, seed_user  # noqa: F401

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Demo",
    capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.oauth2),
    config_schema={
        "type": "object",
        "required": ["site", "rooms"],
        "properties": {
            "site": {"type": "string", "title": "Address"},
            "rooms": {
                "type": "array",
                "title": "Rooms",
                "maxItems": 2,
                "items": {"type": "string", "pattern": "^R"},
            },
            "months": {
                "type": "integer",
                "title": "Months",
                "default": 12,
                "minimum": 1,
                "maximum": 60,
            },
            "archived": {"type": "boolean", "title": "Archived", "default": False},
            "order": {"type": "string", "title": "Order", "enum": ["new", "old"], "default": "new"},
        },
    },
    source_field="rooms",
    oauth=ProviderOAuthConfig(
        authorization_endpoint="https://{site}.example.test/a",
        token_endpoint="https://{site}.example.test/t",
        endpoint_params={"site": "[a-z]+"},
    ),
)


class RoomAdapter(FakeProviderAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.error: Exception | None = None
        self.calls: list[dict[str, Any]] = []

    async def discover_sources(self, **kwargs: Any) -> SourcePage:
        self.calls.append(kwargs)
        if self.error is not None:
            raise self.error
        return SourcePage(
            sources=[
                ExternalSource(provider_source_id="R1", name="General", source_type="room"),
                ExternalSource(
                    provider_source_id="F1",
                    name="Folder",
                    source_type="folder",
                    metadata={"selectable": False},
                ),
            ],
            next_cursor="more",
        )


@dataclass
class Setup:
    tenant: Tenant
    headers: dict[str, str]
    adapter: RoomAdapter
    sent: MagicMock
    lifecycle: SimpleNamespace

    @property
    def url(self) -> str:
        return f"/api/v1/connectors/{self.tenant.connection_id}"


@pytest.fixture
async def setup(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> Setup:
    providers, adapters, adapter = ProviderRegistry(), SyncAdapterRegistry(), RoomAdapter()
    providers.register(REGISTRATION)
    adapters.register(PROVIDER_KEY, adapter)
    monkeypatch.setattr(connectors._setup_service, "provider_registry", providers)
    monkeypatch.setattr(connectors._setup_service, "adapter_registry", adapters)
    sent = MagicMock()
    monkeypatch.setattr(connector_sync.celery_app, "send_task", sent)
    lifecycle = SimpleNamespace(get_valid_oauth_payload=AsyncMock())
    monkeypatch.setattr(connector_setup, "_service", lambda: lifecycle)
    tenant = await seed_tenant(db_session)
    await _sign_in(db_session, tenant.connection_id)
    organization = SimpleNamespace(id=tenant.org_id)
    _, headers = await seed_user(db_session, organization)  # type: ignore[arg-type]
    return Setup(tenant, headers, adapter, sent, lifecycle)


async def _sign_in(session: AsyncSession, connection_id: UUID, payload: Any = None) -> None:
    connection = await session.get_one(ConnectorConnection, connection_id)
    await ConnectorCredentialVault(
        repository=ConnectorRepository(), cipher=connectors._setup_service.vault.cipher
    ).store(
        session,
        connection=connection,
        payload=payload or OAuthCredentialPayload(access_token="token"),
        # Nothing a provider answers may change whose sign-in this is.
        metadata={"site": "acme", "connection_scope": "someone-else"},
    )
    await session.commit()


async def _stored(session: AsyncSession, setup: Setup) -> dict[str, Any]:
    row = await session.scalar(
        select(ConnectorCredential)
        .where(ConnectorCredential.connection_id == setup.tenant.connection_id)
        .execution_options(populate_existing=True)
    )
    assert row is not None
    return row.metadata_json


async def test_setup_asks_only_for_the_list(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    setup: Setup,
) -> None:
    body = (await cov_client.get(f"{setup.url}/setup", headers=setup.headers)).json()
    assert (body["complete"], body["missing"], body["confirmed"]) == (False, ["rooms"], False)
    assert body["has_source_list"] is True
    assert body["source_alternatives"] == []
    assert {field["name"]: field["step"] for field in body["fields"]} == {
        "site": "connect",
        "rooms": "choose",
        "months": "advanced",
        "archived": "advanced",
        "order": "advanced",
    }
    assert body["values"] == {"site": "acme", "months": 12, "archived": False, "order": "new"}

    async def complete() -> bool:
        return await connectors._setup_service.is_complete(
            db_session,
            organization_id=setup.tenant.org_id,
            connection_id=setup.tenant.connection_id,
        )

    assert not await complete()

    # Advanced settings alone do not start a sync.
    saved = await cov_client.put(
        f"{setup.url}/setup", headers=setup.headers, json={"settings": {"months": 6}}
    )
    assert saved.json()["missing"] == ["rooms"] and saved.json()["sync_run_id"] is None
    setup.sent.assert_not_called()

    saved = await cov_client.put(
        f"{setup.url}/setup", headers=setup.headers, json={"settings": {"rooms": ["R1"]}}
    )
    assert saved.status_code == 200, saved.text
    run_id = saved.json()["sync_run_id"]
    assert saved.json()["complete"] is True and run_id is not None
    assert await complete()
    setup.sent.assert_called_once()
    assert setup.sent.call_args.kwargs["kwargs"]["sync_run_id"] == run_id
    stored = await _stored(db_session, setup)
    assert (stored["rooms"], stored["months"], stored["site"]) == (["R1"], 6, "acme")
    review = await db_session.scalar(
        select(ConnectorPermissionReview.is_confirmed).where(
            ConnectorPermissionReview.connection_id == setup.tenant.connection_id
        )
    )
    assert review is True
    audit = await db_session.scalars(
        select(AuditLog.metadata_json).where(
            AuditLog.organization_id == setup.tenant.org_id,
            AuditLog.action == "connector.settings.changed",
        )
    )
    # Names of settings only, no values.
    assert sorted(entry["settings"] for entry in audit) == [["months"], ["rooms"]]

    # Changed again while that sync runs: the next one is a full pass.
    again = await cov_client.put(
        f"{setup.url}/setup", headers=setup.headers, json={"settings": {"rooms": ["R1", "R2"]}}
    )
    assert again.status_code == 200 and again.json()["sync_run_id"] is None
    job = await db_session.get_one(ConnectorSyncJob, setup.tenant.job_id, populate_existing=True)
    assert job.last_full_run_at is not None and job.last_full_run_at.year == 1970


async def test_first_save_creates_the_sync_job(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    setup: Setup,
) -> None:
    await db_session.execute(
        delete(ConnectorSyncJob).where(ConnectorSyncJob.id == setup.tenant.job_id)
    )
    await db_session.commit()
    saved = await cov_client.put(
        f"{setup.url}/setup", headers=setup.headers, json={"settings": {"rooms": ["R1"]}}
    )
    assert saved.status_code == 200, saved.text
    run = await db_session.get_one(ConnectorSyncRun, UUID(saved.json()["sync_run_id"]))
    assert run.organization_id == setup.tenant.org_id


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({"token": "x"}, "unknown setting"),
        ({"site": "evil"}, "site: connect again to change this"),
        ({"rooms": "R1"}, "rooms: wrong type"),
        ({"rooms": ["R1", "R2", "R3"]}, "rooms: too small or too large"),
        ({"rooms": ["x"]}, "rooms: not a valid value"),
        ({"months": True}, "months: wrong type"),
        ({"months": 0}, "months: too small or too large"),
        ({"order": "x"}, "order: not one of the choices"),
    ],
)
def test_wrong_settings_are_refused(settings: dict[str, Any], message: str) -> None:
    with pytest.raises(SettingsError, match=message):
        checked_changes(REGISTRATION, settings)
    good = {"rooms": ["R1"], "months": 3, "archived": True, "order": "old"}
    assert checked_changes(REGISTRATION, good) == good


async def test_wrong_settings_are_not_stored(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    setup: Setup,
) -> None:
    refused = await cov_client.put(
        f"{setup.url}/setup", headers=setup.headers, json={"settings": {"site": "evil"}}
    )
    assert refused.status_code == 422
    assert (await _stored(db_session, setup))["site"] == "acme"


async def test_source_list_belongs_to_the_connection(
    cov_client: AsyncClient,  # noqa: F811
    setup: Setup,
) -> None:
    answer = await cov_client.get(
        f"{setup.url}/sources", headers=setup.headers, params={"query": "gen", "page_size": 5}
    )
    assert answer.status_code == 200, answer.text
    assert answer.json()["next_cursor"] == "more"
    assert [(row["id"], row["selectable"]) for row in answer.json()["items"]] == [
        ("R1", True),
        ("F1", False),
    ]
    call = setup.adapter.calls[0]
    assert (call["query"], call["page_size"]) == ("gen", 5)
    scope = f"{setup.tenant.org_id}:{setup.tenant.connection_id}"
    assert call["decrypted_credential"]["connection_scope"] == scope
    setup.lifecycle.get_valid_oauth_payload.assert_awaited_once()


async def test_source_list_with_a_token_needs_no_refresh(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    setup: Setup,
) -> None:
    await _sign_in(db_session, setup.tenant.connection_id, ApiTokenCredentialPayload(api_token="t"))
    answer = await cov_client.get(f"{setup.url}/sources", headers=setup.headers)
    assert answer.status_code == 200, answer.text
    setup.lifecycle.get_valid_oauth_payload.assert_not_awaited()


@pytest.mark.parametrize(
    ("error", "status", "detail"),
    [
        (ConnectorRateLimitError("x", retry_after_seconds=7), 429, "busy"),
        (ConnectorAuthError("secret"), 409, "sign in to the source again"),
        (ConnectorCredentialError("secret"), 409, "sign in to the source again"),
        (OAuthLifecycleError("secret"), 409, "sign in to the source again"),
        (ConnectorPermissionError("Admin rights are missing."), 409, "Admin rights are missing."),
        (ConnectorContentError("Not readable."), 409, "Not readable."),
        (ConnectorProviderUnavailableError("secret"), 502, "did not answer"),
    ],
)
async def test_source_list_errors_are_plain(
    cov_client: AsyncClient,  # noqa: F811
    setup: Setup,
    error: Exception,
    status: int,
    detail: str,
) -> None:
    setup.adapter.error = error
    answer = await cov_client.get(f"{setup.url}/sources", headers=setup.headers)
    assert answer.status_code == status
    assert detail in answer.text and "secret" not in answer.text
    assert answer.headers.get("Retry-After") == ("7" if status == 429 else None)


async def test_other_organizations_and_members_get_nothing(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    setup: Setup,
) -> None:
    _, _, stranger = await seed_principal(db_session, OrganizationRole.owner)
    organization = SimpleNamespace(id=setup.tenant.org_id)
    _, member = await seed_user(
        db_session,
        organization,  # type: ignore[arg-type]
        OrganizationRole.member,
    )
    for headers, status in ((stranger, 404), (member, 403), ({}, 401)):
        for method, path in (("GET", "setup"), ("PUT", "setup"), ("GET", "sources")):
            body = {"json": {"settings": {"rooms": ["R9"]}}} if method == "PUT" else {}
            answer = await cov_client.request(
                method, f"{setup.url}/{path}", headers=headers, **body
            )
            assert answer.status_code == status, (path, answer.text)
    assert setup.adapter.calls == []
    assert "rooms" not in await _stored(db_session, setup)
    unknown = f"/api/v1/connectors/{uuid4()}/setup"
    assert (await cov_client.get(unknown, headers=setup.headers)).status_code == 404


def test_a_choice_by_id_counts_as_a_choice() -> None:
    """Connections from before the list keep working without a new setup."""
    sharepoint = default_provider_registry.require("microsoft-sharepoint-onedrive")
    assert missing_settings(sharepoint, {}) == ["site_ids"]
    assert missing_settings(sharepoint, {"drive_ids": []}) == ["site_ids"]
    for chosen in ({"site_ids": ["site:a"]}, {"drive_ids": ["drive:a"]}, {"folder_ids": ["f"]}):
        assert missing_settings(sharepoint, chosen) == []
    assert missing_settings(sharepoint, {}, source_id="drive:a") == []
    # Without alternatives only the list counts.
    assert missing_settings(REGISTRATION, {"site": "a"}, source_id="R1") == ["rooms"]
    with pytest.raises(ValueError, match="source_alternatives"):
        ProviderRegistration(**{**REGISTRATION.model_dump(), "source_alternatives": ("nothing",)})
