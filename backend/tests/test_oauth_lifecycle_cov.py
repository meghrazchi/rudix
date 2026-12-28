from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

import app.models  # noqa: F401
from app.core.config import ConnectorOAuthClientSettings
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.credentials import OAuthTokenResponse
from app.domains.connectors.services import oauth_lifecycle as lifecycle
from app.domains.connectors.services.connector_service import ConnectorPlatformService
from app.domains.connectors.services.credential_crypto import CredentialCipher
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.domains.connectors.services.oauth_lifecycle import (
    ConnectorOAuthLifecycleService,
    ConnectorSyncBlockedError,
    OAuthLifecycleError,
    OAuthRefreshError,
    OAuthStateValidationError,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistryError,
    build_default_provider_registry,
)
from app.models.connector import ConnectorConnection
from app.models.enums import (
    ConnectorConnectionStatus,
    ConnectorCredentialStatus,
    OrganizationRole,
)
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.usage import AuditLog
from app.models.user import User

NOW = datetime(2026, 1, 1, tzinfo=UTC)
SCOPES = ["read:confluence-content.all", "read:confluence-space.summary", "offline_access"]


class _TokenClient:
    def __init__(self) -> None:
        self.refresh_error: Exception | None = None
        self.revoked: list[tuple[str, str]] = []
        self.resources: list[dict] | Exception = []
        self.exchange_response = OAuthTokenResponse(
            access_token="acc",
            refresh_token="ref",
            expires_in=3600,
            scopes=SCOPES,
            provider_account_id="acct-1",
        )

    async def exchange_code(self, **kwargs: Any) -> OAuthTokenResponse:
        return self.exchange_response

    async def refresh(self, **kwargs: Any) -> OAuthTokenResponse:
        if self.refresh_error:
            raise self.refresh_error
        return OAuthTokenResponse(access_token="acc2", expires_in=3600, scopes=SCOPES)

    async def revoke(self, *, provider_key: str, token: str, token_type_hint: str) -> None:
        self.revoked.append((token_type_hint, token))

    async def fetch_accessible_resources(self, **kwargs: Any) -> list[dict]:
        if isinstance(self.resources, Exception):
            raise self.resources
        return self.resources


def _service(
    client: _TokenClient | None, *, clients: list[ConnectorOAuthClientSettings] | None = None
) -> ConnectorOAuthLifecycleService:
    repo = ConnectorRepository()
    registry = build_default_provider_registry()
    if clients is None:
        clients = [
            ConnectorOAuthClientSettings(
                provider_key="atlassian", client_id="cid", client_secret="sec"
            )
        ]
    return ConnectorOAuthLifecycleService(
        repository=repo,
        platform_service=ConnectorPlatformService(repository=repo, provider_registry=registry),
        provider_registry=registry,
        vault=ConnectorCredentialVault(
            repository=repo, cipher=CredentialCipher(secret="s", key_id="k")
        ),
        token_client=client,
        oauth_client_settings=clients,
    )


async def _seed(db: AsyncSession) -> tuple[UUID, UUID]:
    org = Organization(name="OL", slug=f"ol-{uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    user = User(
        organization_id=org.id, external_auth_id=f"u-{uuid4()}", email=f"{uuid4().hex[:6]}@x.test"
    )
    db.add(user)
    await db.flush()
    db.add(
        OrganizationMember(
            organization_id=org.id, user_id=user.id, role=OrganizationRole.admin.value
        )
    )
    await db.flush()
    return org.id, user.id


async def _connect(
    db: AsyncSession, svc: ConnectorOAuthLifecycleService, org: UUID, user: UUID
) -> ConnectorConnection:
    res = await svc.begin_connect(
        db,
        organization_id=org,
        provider_key="confluence",
        redirect_uri="https://app.test/cb",
        user_id=user,
        display_name="Conf",
        now=NOW,
    )
    return await svc.complete_callback(
        db, organization_id=org, state=res.state, code="c", user_id=user, now=NOW
    )


async def _audit_actions(db: AsyncSession) -> list[str]:
    rows = await db.execute(select(AuditLog.action))
    return [r[0] for r in rows.all()]


# ------------------------------------------------------------------ begin_connect


@pytest.mark.asyncio
async def test_begin_connect_failure_modes(db_session: AsyncSession) -> None:
    org, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    with pytest.raises(ProviderRegistryError, match="not registered"):
        await svc.begin_connect(
            db_session, organization_id=org, provider_key="local_files", redirect_uri="u"
        )
    with pytest.raises(OAuthLifecycleError):
        await svc.begin_connect(
            db_session,
            organization_id=org,
            provider_key="confluence",
            redirect_uri="u",
            requested_scopes=["bogus:scope"],
        )
    unconfigured = _service(_TokenClient(), clients=[])
    with pytest.raises(OAuthLifecycleError, match="not configured for provider 'confluence'"):
        await unconfigured.begin_connect(
            db_session, organization_id=org, provider_key="confluence", redirect_uri="u"
        )


@pytest.mark.asyncio
async def test_begin_connect_authorization_url_uses_state_and_client(
    db_session: AsyncSession,
) -> None:
    org, user = await _seed(db_session)
    result = await _service(_TokenClient()).begin_connect(
        db_session,
        organization_id=org,
        provider_key="confluence",
        redirect_uri="https://app.test/cb",
        user_id=user,
        now=NOW,
    )
    assert f"state={result.state}" in result.authorization_url
    assert "client_id=cid" in result.authorization_url
    assert result.expires_at == NOW + timedelta(seconds=600)


# ------------------------------------------------------------------ callbacks


@pytest.mark.asyncio
async def test_provider_error_callback_consumes_state_and_audits(
    db_session: AsyncSession,
) -> None:
    org, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    res = await svc.begin_connect(
        db_session, organization_id=org, provider_key="confluence", redirect_uri="u", now=NOW
    )
    with pytest.raises(OAuthStateValidationError, match="provider returned an error"):
        await svc.complete_callback(
            db_session, organization_id=org, state=res.state, error="access_denied", now=NOW
        )
    assert "connector.oauth.callback_failed" in await _audit_actions(db_session)
    with pytest.raises(OAuthStateValidationError, match="already been used"):
        await svc.complete_callback(
            db_session, organization_id=org, state=res.state, code="c", now=NOW
        )


@pytest.mark.asyncio
async def test_callback_requires_code_client_and_unexpired_state(
    db_session: AsyncSession,
) -> None:
    org, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    res = await svc.begin_connect(
        db_session, organization_id=org, provider_key="confluence", redirect_uri="u", now=NOW
    )
    with pytest.raises(OAuthStateValidationError, match="code is required"):
        await svc.complete_callback(
            db_session, organization_id=org, state=res.state, code="  ", now=NOW
        )
    no_client = _service(None)
    with pytest.raises(OAuthLifecycleError, match="token client is not configured"):
        await no_client.complete_callback(
            db_session, organization_id=org, state=res.state, code="c", now=NOW
        )
    with pytest.raises(OAuthStateValidationError, match="has expired"):
        await svc.complete_callback(
            db_session,
            organization_id=org,
            state=res.state,
            code="c",
            now=NOW + timedelta(hours=1),
        )


@pytest.mark.asyncio
async def test_public_callback_creates_connection_with_resource_metadata(
    db_session: AsyncSession,
) -> None:
    org, user = await _seed(db_session)
    client = _TokenClient()
    client.resources = [{"id": "cloud-9", "url": "https://acme.atlassian.net/"}]
    svc = _service(client)
    res = await svc.begin_connect(
        db_session,
        organization_id=org,
        provider_key="confluence",
        redirect_uri="u",
        user_id=user,
        now=NOW,
    )
    connection = await svc.complete_callback_public(
        db_session, state=res.state, code="code", now=NOW
    )
    assert connection.organization_id == org
    diag = await svc.diagnostics(db_session, organization_id=org, connection_id=connection.id)
    assert diag["provider_key"] == "confluence"
    assert diag["credential_status"] == ConnectorCredentialStatus.active.value
    credential = await ConnectorRepository().get_current_credential(
        db_session, organization_id=org, connection_id=connection.id
    )
    assert credential is not None
    assert credential.metadata_json["cloud_id"] == "cloud-9"
    assert credential.metadata_json["site_url"] == "https://acme.atlassian.net"
    assert credential.metadata_json["oauth_flow"] == "callback"
    assert "'acc'" not in str(diag)
    assert "'ref'" not in str(diag)

    with pytest.raises(OAuthStateValidationError, match="already been used"):
        await svc.complete_callback_public(db_session, state=res.state, code="code", now=NOW)
    with pytest.raises(OAuthStateValidationError, match="invalid"):
        await svc.complete_callback_public(db_session, state="nope", code="code", now=NOW)


@pytest.mark.asyncio
async def test_public_callback_rejects_expired_state(db_session: AsyncSession) -> None:
    org, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    res = await svc.begin_connect(
        db_session, organization_id=org, provider_key="confluence", redirect_uri="u", now=NOW
    )
    with pytest.raises(OAuthStateValidationError, match="has expired"):
        await svc.complete_callback_public(
            db_session, state=res.state, code="c", now=NOW + timedelta(days=1)
        )


@pytest.mark.asyncio
async def test_state_from_other_organization_is_invalid(db_session: AsyncSession) -> None:
    org_a, _ = await _seed(db_session)
    org_b, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    res = await svc.begin_connect(
        db_session, organization_id=org_a, provider_key="confluence", redirect_uri="u", now=NOW
    )
    with pytest.raises(OAuthStateValidationError, match="invalid"):
        await svc.complete_callback(
            db_session, organization_id=org_b, state=res.state, code="c", now=NOW
        )


@pytest.mark.asyncio
async def test_callback_scope_validation_failure_is_safe(db_session: AsyncSession) -> None:
    org, _ = await _seed(db_session)
    client = _TokenClient()
    client.exchange_response = OAuthTokenResponse(
        access_token="a", scopes=["totally:unknown", "read:confluence-content.all"]
    )
    svc = _service(client)
    res = await svc.begin_connect(
        db_session, organization_id=org, provider_key="confluence", redirect_uri="u", now=NOW
    )
    with pytest.raises(OAuthLifecycleError, match="not allowed"):
        await svc.complete_callback(
            db_session, organization_id=org, state=res.state, code="c", now=NOW
        )


@pytest.mark.asyncio
async def test_reconnect_reuses_existing_connection(db_session: AsyncSession) -> None:
    org, user = await _seed(db_session)
    svc = _service(_TokenClient())
    connection = await _connect(db_session, svc, org, user)
    res = await svc.begin_connect(
        db_session,
        organization_id=org,
        provider_key="confluence",
        redirect_uri="u",
        connection_id=connection.id,
        now=NOW,
    )
    again = await svc.complete_callback(
        db_session, organization_id=org, state=res.state, code="c2", user_id=user, now=NOW
    )
    assert again.id == connection.id
    assert "connector.oauth.reconnected" in await _audit_actions(db_session)


# ------------------------------------------------------------------ accessible resources


@pytest.mark.asyncio
async def test_accessible_resources_failures_are_non_fatal() -> None:
    client = _TokenClient()
    svc = _service(client)
    client.resources = RuntimeError("boom")
    assert (
        await svc._fetch_accessible_resources_metadata(provider_key="confluence", access_token="t")
        == {}
    )
    client.resources = []
    assert (
        await svc._fetch_accessible_resources_metadata(provider_key="confluence", access_token="t")
        == {}
    )
    assert (
        await svc._fetch_accessible_resources_metadata(
            provider_key="google_drive", access_token="t"
        )
        == {}
    )
    assert (
        await svc._fetch_accessible_resources_metadata(provider_key="unknown", access_token="t")
        == {}
    )
    assert (
        await _service(None)._fetch_accessible_resources_metadata(
            provider_key="confluence", access_token="t"
        )
        == {}
    )


# ------------------------------------------------------------------ payload + refresh


@pytest.mark.asyncio
async def test_get_valid_payload_fresh_expired_and_blocked(db_session: AsyncSession) -> None:
    org, user = await _seed(db_session)
    client = _TokenClient()
    svc = _service(client)
    connection = await _connect(db_session, svc, org, user)

    fresh = await svc.get_valid_oauth_payload(
        db_session, organization_id=org, connection_id=connection.id, now=NOW + timedelta(minutes=1)
    )
    assert fresh.access_token == "acc"

    refreshed = await svc.get_valid_oauth_payload(
        db_session, organization_id=org, connection_id=connection.id, now=NOW + timedelta(hours=2)
    )
    assert refreshed.access_token == "acc2"
    assert refreshed.refresh_token == "ref"  # old refresh token retained
    assert "connector.oauth.token_refreshed" in await _audit_actions(db_session)

    await svc.disconnect(db_session, organization_id=org, connection_id=connection.id, now=NOW)
    with pytest.raises(ConnectorSyncBlockedError):
        await svc.get_valid_oauth_payload(
            db_session, organization_id=org, connection_id=connection.id, now=NOW
        )


@pytest.mark.asyncio
async def test_refresh_requires_client_and_handles_provider_failure(
    db_session: AsyncSession,
) -> None:
    org, user = await _seed(db_session)
    client = _TokenClient()
    svc = _service(client)
    connection = await _connect(db_session, svc, org, user)

    with pytest.raises(OAuthRefreshError, match="not configured"):
        await _service(None).refresh_oauth_credential(
            db_session, organization_id=org, connection_id=connection.id
        )

    # A short outage says nothing about the sign-in: the connection stays as it is.
    client.refresh_error = lifecycle.OAuthUnavailableError("down")
    with pytest.raises(lifecycle.OAuthRefreshUnavailableError):
        await svc.refresh_oauth_credential(
            db_session, organization_id=org, connection_id=connection.id, now=NOW
        )
    assert connection.status == ConnectorConnectionStatus.active.value

    client.refresh_error = RuntimeError("provider said: secret-detail")
    with pytest.raises(OAuthRefreshError) as exc:
        await svc.refresh_oauth_credential(
            db_session, organization_id=org, connection_id=connection.id, now=NOW
        )
    assert "secret-detail" not in str(exc.value)
    assert connection.status != ConnectorConnectionStatus.active.value
    assert "connector.oauth.refresh_failed" in await _audit_actions(db_session)


@pytest.mark.asyncio
async def test_refresh_with_disallowed_scopes_marks_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed(db_session)
    svc = _service(_TokenClient())
    connection = await _connect(db_session, svc, org, user)

    def reject(*a: Any, **k: Any) -> list[str]:
        raise ProviderRegistryError("scopes no longer allowed")

    monkeypatch.setattr(lifecycle, "_resolve_effective_oauth_scopes", reject)
    with pytest.raises(OAuthRefreshError, match="refresh failed"):
        await svc.refresh_oauth_credential(
            db_session, organization_id=org, connection_id=connection.id, now=NOW
        )
    assert "connector.oauth.refresh_failed" in await _audit_actions(db_session)


# ------------------------------------------------------------------ disconnect/delete


@pytest.mark.asyncio
async def test_disconnect_revokes_both_tokens_and_delete_removes_connection(
    db_session: AsyncSession,
) -> None:
    org, user = await _seed(db_session)
    client = _TokenClient()
    svc = _service(client)
    connection = await _connect(db_session, svc, org, user)

    await svc.delete_connection(
        db_session, organization_id=org, connection_id=connection.id, user_id=user, now=NOW
    )
    assert client.revoked == [("refresh_token", "ref"), ("access_token", "acc")]
    actions = await _audit_actions(db_session)
    assert "connector.connection.revoked" in actions
    with pytest.raises(Exception):  # noqa: B017 - boundary error for a deleted connection
        await svc.diagnostics(db_session, organization_id=org, connection_id=connection.id)


@pytest.mark.asyncio
async def test_disconnect_without_credential_and_other_org_isolation(
    db_session: AsyncSession,
) -> None:
    org, user = await _seed(db_session)
    other_org, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    platform = svc.platform_service
    bare = await platform.create_connection(
        db_session,
        organization_id=org,
        provider_key="confluence",
        display_name="Bare",
        collection_id=None,
        created_by_user_id=user,
        external_account_id=None,
        auth_config={"provider_key": "confluence", "token": "leak"},
    )
    diag = await svc.diagnostics(db_session, organization_id=org, connection_id=bare.id)
    assert diag["auth_type"] is None and diag["scopes"] == [] and diag["expires_at"] is None
    assert diag["metadata"]["token"] != "leak"

    with pytest.raises(Exception):  # noqa: B017 - other org must not see the connection
        await svc.disconnect(db_session, organization_id=other_org, connection_id=bare.id)

    result = await svc.disconnect(db_session, organization_id=org, connection_id=bare.id, now=NOW)
    assert result["status"] == ConnectorConnectionStatus.revoked.value
    assert result["remote_revoked_token_count"] == 0


# ------------------------------------------------------------------ pure helpers


def test_scope_and_expiry_helpers() -> None:
    assert lifecycle._normalize_scopes([" a ", "a", "", "b"]) == ["a", "b"]
    naive = datetime(2026, 1, 1)
    assert lifecycle._as_aware(naive).tzinfo is UTC
    assert lifecycle._is_expired(None, NOW, 60) is False
    assert lifecycle._is_expired(NOW + timedelta(seconds=30), NOW, 60) is True
    assert lifecycle._is_expired(NOW + timedelta(seconds=90), NOW, 60) is False
    absolute = OAuthTokenResponse(access_token="a", expires_at=naive)
    assert lifecycle._resolve_expires_at(absolute, NOW) == naive.replace(tzinfo=UTC)
    relative = OAuthTokenResponse(access_token="a", expires_in=10)
    assert lifecycle._resolve_expires_at(relative, NOW) == NOW + timedelta(seconds=10)
    assert lifecycle._resolve_expires_at(OAuthTokenResponse(access_token="a"), NOW) is None


def test_effective_scopes_fallback_and_errors() -> None:
    registry = build_default_provider_registry()
    required = list(registry.require("confluence").oauth.required_scopes)  # type: ignore[union-attr]
    # token response omits required scopes -> fall back to what was requested
    assert (
        lifecycle._resolve_effective_oauth_scopes(
            registry, "confluence", ["openid"], fallback_scopes=required
        )
        == required
    )
    with pytest.raises(ProviderRegistryError, match="missing required"):
        lifecycle._resolve_effective_oauth_scopes(registry, "confluence", [], fallback_scopes=[])
    with pytest.raises(ProviderRegistryError, match="not allowed"):
        lifecycle._resolve_effective_oauth_scopes(
            registry, "confluence", [*required, "evil:scope"], fallback_scopes=required
        )
    with pytest.raises(ProviderRegistryError, match="not registered"):
        lifecycle._resolve_effective_oauth_scopes(registry, "local_files", [], fallback_scopes=[])
