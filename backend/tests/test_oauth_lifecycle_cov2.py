"""Coverage round 2: remaining OAuth lifecycle guards and error paths."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession
from test_oauth_lifecycle_cov import (
    NOW,
    _connect,
    _seed,
    _service,
    _TokenClient,
)

from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderRegistration,
)
from app.domains.connectors.services import oauth_lifecycle as lifecycle
from app.domains.connectors.services.connector_service import ConnectorBoundaryError
from app.domains.connectors.services.credential_vault import ConnectorCredentialError
from app.domains.connectors.services.oauth_lifecycle import (
    OAuthLifecycleError,
    OAuthRefreshError,
)
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.models.collection import Collection
from app.models.enums import ConnectorAuthType, ConnectorCredentialStatus


def _plain_registry() -> ProviderRegistry:
    registry = ProviderRegistry()
    registry.register(
        ProviderRegistration(
            key="plainprov",
            display_name="Plain",
            capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.api_token),
        )
    )
    return registry


@pytest.mark.asyncio
async def test_begin_connect_rejects_provider_without_oauth(db_session: AsyncSession) -> None:
    org, _ = await _seed(db_session)
    svc = _service(_TokenClient())
    svc.provider_registry = _plain_registry()
    with pytest.raises(OAuthLifecycleError, match="does not support OAuth"):
        await svc.begin_connect(
            db_session, organization_id=org, provider_key="plainprov", redirect_uri="u"
        )
    with pytest.raises(OAuthLifecycleError, match="does not support OAuth"):
        lifecycle._resolve_effective_oauth_scopes(
            _plain_registry(), "plainprov", [], fallback_scopes=[]
        )


@pytest.mark.asyncio
async def test_begin_connect_checks_collection_ownership(db_session: AsyncSession) -> None:
    org, user = await _seed(db_session)
    other_org, other_user = await _seed(db_session)
    mine = Collection(organization_id=org, owner_id=user, name="Mine", access_policy="org_wide")
    theirs = Collection(
        organization_id=other_org, owner_id=other_user, name="Theirs", access_policy="org_wide"
    )
    db_session.add_all([mine, theirs])
    await db_session.flush()
    svc = _service(_TokenClient())
    result = await svc.begin_connect(
        db_session,
        organization_id=org,
        provider_key="confluence",
        redirect_uri="https://app.test/cb",
        user_id=user,
        collection_id=mine.id,
        now=NOW,
    )
    assert result.state
    with pytest.raises(ConnectorBoundaryError, match="collection not found"):
        await svc.begin_connect(
            db_session,
            organization_id=org,
            provider_key="confluence",
            redirect_uri="https://app.test/cb",
            collection_id=theirs.id,
        )


@pytest.mark.asyncio
async def test_non_oauth_credential_payload_is_rejected_and_not_refreshable(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed(db_session)
    svc = _service(_TokenClient())
    connection = await _connect(db_session, svc, org, user)
    credential = await svc.repository.get_current_credential(
        db_session, organization_id=org, connection_id=connection.id
    )
    assert credential is not None

    async def api_token_payload(*a: Any, **k: Any) -> Any:
        return credential, SimpleNamespace(refresh_token=None)

    monkeypatch.setattr(svc.vault, "load_current", api_token_payload)
    with pytest.raises(lifecycle.ConnectorCredentialError, match="is not OAuth"):
        await svc.get_valid_oauth_payload(
            db_session, organization_id=org, connection_id=connection.id, now=NOW
        )
    with pytest.raises(OAuthRefreshError, match="cannot be refreshed"):
        await svc.refresh_oauth_credential(
            db_session, organization_id=org, connection_id=connection.id, now=NOW
        )
    assert credential.status == ConnectorCredentialStatus.error.value
    assert connection.auth_config_json["refresh_error"] == "missing_refresh_token"


@pytest.mark.asyncio
async def test_disconnect_tolerates_unreadable_credential(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed(db_session)
    client = _TokenClient()
    svc = _service(client)
    connection = await _connect(db_session, svc, org, user)

    async def unreadable(*a: Any, **k: Any) -> Any:
        raise ConnectorCredentialError("cannot decrypt")

    monkeypatch.setattr(svc.vault, "load_current", unreadable)
    result = await svc.disconnect(db_session, organization_id=org, connection_id=connection.id)
    assert result["remote_revoked_token_count"] == 0
    assert client.revoked == []


@pytest.mark.asyncio
async def test_connection_for_state_propagates_boundary_errors(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    org, user = await _seed(db_session)
    svc = _service(_TokenClient())

    async def boom(*a: Any, **k: Any) -> Any:
        raise ConnectorBoundaryError("collection not found for organization")

    monkeypatch.setattr(svc.platform_service, "create_connection", boom)
    state = SimpleNamespace(
        connection_id=None,
        provider_key="confluence",
        display_name=None,
        collection_id=None,
        created_by_user_id=user,
        external_account_id=None,
        config_json=None,
    )
    with pytest.raises(ConnectorBoundaryError, match="collection not found"):
        await svc._connection_for_state(
            db_session,
            organization_id=org,
            oauth_state=state,
            external_account_id=None,  # type: ignore[arg-type]
        )


@pytest.mark.asyncio
async def test_revoke_without_client_and_provider_key_lookup(db_session: AsyncSession) -> None:
    org, user = await _seed(db_session)
    payload = SimpleNamespace(refresh_token="r", access_token="a")
    assert (
        await _service(None)._revoke_remote_tokens(provider_key="confluence", payload=payload)  # type: ignore[arg-type]
        == (0, False)
    )

    svc = _service(_TokenClient())
    connection = await svc.platform_service.create_connection(
        db_session,
        organization_id=org,
        provider_key="confluence",
        display_name="NoKey",
        created_by_user_id=user,
        auth_config={"provider_key": "  "},
    )
    assert await svc._provider_key(db_session, connection) == "confluence"
    connection.auth_config_json = {"provider_key": " Confluence "}
    assert await svc._provider_key(db_session, connection) == "confluence"
