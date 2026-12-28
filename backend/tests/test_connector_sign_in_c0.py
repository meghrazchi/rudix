"""Sign-in variants providers need: proof key, scope separator, revocation, one refresh (C0c)."""

from __future__ import annotations

import base64
import hashlib
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ConnectorOAuthClientSettings
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.domains.connectors.services.connector_service import ConnectorPlatformService
from app.domains.connectors.services.credential_crypto import CredentialCipher
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.domains.connectors.services.oauth_http_client import HttpOAuthTokenClient
from app.domains.connectors.services.oauth_lifecycle import (
    ConnectorOAuthLifecycleService,
    OAuthLifecycleError,
)
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.models.connector_credential import ConnectorOAuthState
from app.models.enums import ConnectorAuthType
from tests.test_oauth_http_client_cov import _form, _patch_transport
from tests.test_oauth_lifecycle_cov import NOW, _seed

CLIENT = ConnectorOAuthClientSettings(provider_key="demo", client_id="cid", client_secret="sec")


def _registry(**oauth: Any) -> ProviderRegistry:
    registry = ProviderRegistry()
    registry.register(
        ProviderRegistration(
            key="demo",
            display_name="Demo",
            capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.oauth2),
            oauth=ProviderOAuthConfig(
                authorization_endpoint="https://demo.example.test/a",
                token_endpoint="https://demo.example.test/t",
                default_scopes=("one", "two"),
                required_scopes=("one", "two"),
                **oauth,
            ),
        )
    )
    return registry


def _token_client(registry: ProviderRegistry) -> HttpOAuthTokenClient:
    return HttpOAuthTokenClient(provider_registry=registry, client_settings=[CLIENT])


def _lifecycle(registry: ProviderRegistry) -> ConnectorOAuthLifecycleService:
    repository = ConnectorRepository()
    return ConnectorOAuthLifecycleService(
        repository=repository,
        platform_service=ConnectorPlatformService(
            repository=repository, provider_registry=registry
        ),
        provider_registry=registry,
        vault=ConnectorCredentialVault(
            repository=repository, cipher=CredentialCipher(secret="s", key_id="k")
        ),
        token_client=_token_client(registry),
        oauth_client_settings=[CLIENT],
    )


async def test_proof_key_state_and_scopes_reach_the_provider(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    answers = iter(
        [
            {"access_token": "a1", "refresh_token": "r1", "scope": "one,two", "expires_in": 60},
            {"access_token": "a2", "refresh_token": "r2", "scope": "one,two", "expires_in": 60},
        ]
    )
    seen = _patch_transport(monkeypatch, lambda _: httpx.Response(200, json=next(answers)))
    service = _lifecycle(
        _registry(
            use_pkce=True,
            scope_separator=",",
            exchange_sends=("scope", "state"),
            refresh_sends_scope=False,
        )
    )
    org, user = await _seed(db_session)
    begun = await service.begin_connect(
        db_session,
        organization_id=org,
        provider_key="demo",
        redirect_uri="https://app.test/cb",
        user_id=user,
        display_name="Demo",
        now=NOW,
    )
    asked = {k: v[0] for k, v in parse_qs(urlsplit(begun.authorization_url).query).items()}
    assert (asked["scope"], asked["code_challenge_method"]) == ("one,two", "S256")

    connection = await service.complete_callback(
        db_session, organization_id=org, state=begun.state, code="c", user_id=user, now=NOW
    )
    form = _form(seen[0])
    digest = hashlib.sha256(form["code_verifier"].encode()).digest()
    assert asked["code_challenge"] == base64.urlsafe_b64encode(digest).decode().rstrip("=")
    assert (form["scope"], form["state"]) == ("one,two", begun.state)

    # The proof is encrypted while it waits, and gone from the stored sign-in.
    row = (await db_session.execute(ConnectorOAuthState.__table__.select())).mappings().one()
    assert form["code_verifier"] not in json.dumps(dict(row), default=str)
    credential, payload = await service.vault.load_current(
        db_session, organization_id=org, connection_id=connection.id
    )
    assert not [key for key in credential.metadata_json if "pkce" in key]
    assert payload.scopes == ["one", "two"]

    # Two workers with the same expired token: the second one gets what the first one stored.
    async def refresh() -> Any:
        return await service.refresh_oauth_credential(
            db_session,
            organization_id=org,
            connection_id=connection.id,
            now=NOW,
            used_access_token="a1",
        )

    assert (await refresh()).access_token == "a2"
    assert (await refresh()).access_token == "a2"
    assert len(seen) == 2
    assert "scope" not in _form(seen[1])


async def test_customer_address_is_checked_and_used(db_session: AsyncSession) -> None:
    registry = _registry()
    oauth = registry.require("demo").oauth
    assert oauth is not None
    oauth = oauth.model_copy(
        update={
            "authorization_endpoint": "https://{site}.example.test/a",
            "endpoint_params": {"site": "[a-z]+"},
        }
    )
    registry._providers["demo"] = registry.require("demo").model_copy(update={"oauth": oauth})
    service = _lifecycle(registry)
    org, user = await _seed(db_session)

    async def connect(site: str) -> str:
        begun = await service.begin_connect(
            db_session,
            organization_id=org,
            provider_key="demo",
            redirect_uri="https://app.test/cb",
            user_id=user,
            display_name="Demo",
            config={"site": site},
            now=NOW,
        )
        return begun.authorization_url

    assert (await connect("acme")).startswith("https://acme.example.test/a?")
    with pytest.raises(OAuthLifecycleError, match="site"):
        await connect("evil.test/")
    assert service._endpoint_config("demo", {"site": "acme"}) == {"config": {"site": "acme"}}


async def test_exchange_sends_nothing_extra_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_transport(monkeypatch, lambda _: httpx.Response(200, json={"access_token": "a"}))
    await _token_client(_registry()).exchange_code(
        provider_key="demo", code="c", redirect_uri="https://x/cb", scopes=["one"], state="s"
    )
    assert set(_form(seen[0])) == {
        "grant_type",
        "code",
        "redirect_uri",
        "client_id",
        "client_secret",
    }


@pytest.mark.parametrize(
    ("style", "method", "authorization", "body"),
    [
        ("form", "POST", None, "token=tok"),
        ("bearer_post", "POST", "Bearer tok", ""),
        ("bearer_delete", "DELETE", "Bearer tok", ""),
        ("client_delete", "DELETE", "Basic Y2lkOnNlYw==", '{"access_token":"tok"}'),
        ("client_form", "POST", "Basic Y2lkOnNlYw==", "token=tok"),
        (
            "json",
            "POST",
            None,
            '{"token":"tok","token_type_hint":"access_token","client_id":"cid","client_secret":"sec"}',
        ),
    ],
)
async def test_revocation_styles(
    monkeypatch: pytest.MonkeyPatch,
    style: str,
    method: str,
    authorization: str | None,
    body: str,
) -> None:
    seen = _patch_transport(monkeypatch, lambda _: httpx.Response(204))
    endpoint = "https://demo.example.test/apps/{client_id}/r"
    if style != "client_delete":
        endpoint = "https://demo.example.test/r"
    client = _token_client(_registry(revoke_endpoint=endpoint, revoke_style=style))
    await client.revoke(provider_key="demo", token="tok", token_type_hint="access_token")
    request = seen[0]
    assert (request.method, request.headers.get("Authorization")) == (method, authorization)
    assert request.content.decode().startswith(body)
    assert request.url.path == ("/apps/cid/r" if style == "client_delete" else "/r")
