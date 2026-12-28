from __future__ import annotations

import base64
import json
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs

import httpx
import pytest

from app.core.config import ConnectorOAuthClientSettings
from app.domains.connectors.services import oauth_http_client as mod
from app.domains.connectors.services.oauth_http_client import HttpOAuthTokenClient
from app.domains.connectors.services.oauth_lifecycle import (
    OAuthLifecycleError,
    OAuthUnavailableError,
)
from app.domains.connectors.services.provider_registry import (
    ProviderRegistry,
    default_provider_registry,
)

_REAL_CLIENT = httpx.AsyncClient


def _patch_transport(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(wrapped)
        return _REAL_CLIENT(*args, **kwargs)

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)
    return seen


def _client(*provider_keys: str) -> HttpOAuthTokenClient:
    return HttpOAuthTokenClient(
        client_settings=[
            ConnectorOAuthClientSettings(provider_key=key, client_id="cid", client_secret="csecret")
            for key in provider_keys
        ],
        timeout_seconds=3,
    )


def _form(request: httpx.Request) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(request.content.decode()).items()}


@pytest.mark.asyncio
async def test_exchange_code_post_auth_sends_client_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _patch_transport(
        monkeypatch,
        lambda r: httpx.Response(200, json={"access_token": "at", "refresh_token": "rt"}),
    )
    token = await _client("google_drive").exchange_code(
        provider_key="google_drive", code="c0de", redirect_uri="https://x/cb", scopes=["a"]
    )
    assert token.access_token == "at" and token.refresh_token == "rt"
    assert str(seen[0].url) == "https://oauth2.googleapis.com/token"
    assert _form(seen[0]) == {
        "grant_type": "authorization_code",
        "code": "c0de",
        "redirect_uri": "https://x/cb",
        "client_id": "cid",
        "client_secret": "csecret",
    }
    assert "authorization" not in seen[0].headers


@pytest.mark.asyncio
async def test_exchange_code_basic_auth_provider_uses_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _patch_transport(monkeypatch, lambda r: httpx.Response(200, json={"access_token": "n"}))
    await _client("notion").exchange_code(
        provider_key="notion", code="c", redirect_uri="https://x/cb", scopes=[]
    )
    expected = base64.b64encode(b"cid:csecret").decode()
    assert seen[0].headers["authorization"] == f"Basic {expected}"
    form = _form(seen[0])
    assert "client_secret" not in form and "client_id" not in form


@pytest.mark.asyncio
async def test_refresh_includes_scope_and_basic_auth_variants(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen = _patch_transport(monkeypatch, lambda r: httpx.Response(200, json={"access_token": "n"}))
    client = _client("google_drive", "notion")
    await client.refresh(provider_key="google_drive", refresh_token="rt", scopes=["s1", "s2"])
    form = _form(seen[0])
    assert form["grant_type"] == "refresh_token"
    assert form["scope"] == "s1 s2" and form["client_secret"] == "csecret"

    await client.refresh(provider_key="notion", refresh_token="rt", scopes=[])
    form = _form(seen[1])
    assert "scope" not in form and "client_secret" not in form
    assert seen[1].headers["authorization"].startswith("Basic ")


@pytest.mark.asyncio
async def test_unconfigured_provider_and_unsupported_oauth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = _client("google_drive")
    with pytest.raises(OAuthLifecycleError, match="not configured"):
        await client.exchange_code(provider_key="notion", code="c", redirect_uri="u", scopes=[])
    with pytest.raises(OAuthLifecycleError, match="not configured"):
        await client.refresh(provider_key="  NOTION ", refresh_token="r", scopes=[])

    class _Provider:
        oauth = None

    class _Registry:
        def require(self, key: str) -> _Provider:
            return _Provider()

    no_oauth = HttpOAuthTokenClient(
        provider_registry=_Registry(),  # type: ignore[arg-type]
        client_settings=client.client_settings,
    )
    with pytest.raises(OAuthLifecycleError, match="does not support OAuth"):
        await no_oauth.exchange_code(
            provider_key="google_drive", code="c", redirect_uri="u", scopes=[]
        )
    with pytest.raises(OAuthLifecycleError, match="does not support OAuth"):
        await no_oauth.refresh(provider_key="google_drive", refresh_token="r", scopes=[])
    # Revoke silently returns when provider has no OAuth config.
    await no_oauth.revoke(provider_key="google_drive", token="t", token_type_hint="access_token")


@pytest.mark.asyncio
async def test_token_endpoint_error_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client("google_drive")

    async def call() -> None:
        await client.refresh(provider_key="google_drive", refresh_token="r", scopes=[])

    _patch_transport(monkeypatch, lambda r: httpx.Response(500, text="<html>secret</html>"))
    with pytest.raises(OAuthUnavailableError) as exc:
        await call()
    assert str(exc.value).endswith("(HTTP 500)")
    assert "secret" not in str(exc.value)

    _patch_transport(monkeypatch, lambda r: httpx.Response(409, json={"error": "conflict"}))
    with pytest.raises(OAuthUnavailableError, match=r"\(HTTP 409\)"):
        await call()

    _patch_transport(monkeypatch, lambda r: httpx.Response(400, json={"error": " invalid_grant "}))
    with pytest.raises(OAuthLifecycleError, match=r"\(HTTP 400: invalid_grant\)"):
        await call()

    _patch_transport(monkeypatch, lambda r: httpx.Response(400, json={"error": 5}))
    with pytest.raises(OAuthLifecycleError, match=r"\(HTTP 400\)"):
        await call()

    _patch_transport(monkeypatch, lambda r: httpx.Response(400, json=["x"]))
    with pytest.raises(OAuthLifecycleError, match=r"\(HTTP 400\)"):
        await call()

    def unreachable(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=r)

    _patch_transport(monkeypatch, unreachable)
    with pytest.raises(OAuthUnavailableError, match="unreachable"):
        await call()

    _patch_transport(monkeypatch, lambda r: httpx.Response(200, text="<html>secret</html>"))
    with pytest.raises(OAuthUnavailableError, match="no JSON"):
        await call()

    _patch_transport(monkeypatch, lambda r: httpx.Response(200, json=["not", "dict"]))
    with pytest.raises(OAuthLifecycleError, match="invalid payload"):
        await call()


@pytest.mark.asyncio
async def test_fetch_accessible_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client("confluence")
    seen = _patch_transport(
        monkeypatch, lambda r: httpx.Response(200, json=[{"id": "cloud", "url": "https://a"}])
    )
    out = await client.fetch_accessible_resources(access_token="tok", endpoint="https://api/x")
    assert out == [{"id": "cloud", "url": "https://a"}]
    assert seen[0].headers["authorization"] == "Bearer tok"

    _patch_transport(monkeypatch, lambda r: httpx.Response(200, json={"a": 1}))
    with pytest.raises(OAuthLifecycleError, match="unexpected payload"):
        await client.fetch_accessible_resources(access_token="t", endpoint="https://api/x")

    _patch_transport(monkeypatch, lambda r: httpx.Response(403))
    with pytest.raises(OAuthLifecycleError, match="HTTP 403"):
        await client.fetch_accessible_resources(access_token="t", endpoint="https://api/x")

    def unreachable(r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=r)

    _patch_transport(monkeypatch, unreachable)
    with pytest.raises(OAuthLifecycleError, match="unreachable"):
        await client.fetch_accessible_resources(access_token="t", endpoint="https://api/x")


@pytest.mark.asyncio
async def test_revoke_is_best_effort(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _client("google_drive", "notion")
    seen = _patch_transport(monkeypatch, lambda r: httpx.Response(400))
    await client.revoke(provider_key="google_drive", token="tok", token_type_hint="refresh_token")
    assert _form(seen[0]) == {
        "token": "tok",
        "token_type_hint": "refresh_token",
        "client_id": "cid",
        "client_secret": "csecret",
    }

    _patch_transport(monkeypatch, lambda r: httpx.Response(503))
    with pytest.raises(OAuthUnavailableError, match=r"\(HTTP 503\)"):
        await client.revoke(provider_key="google_drive", token="t", token_type_hint="access_token")

    def no_answer(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down")

    _patch_transport(monkeypatch, no_answer)
    with pytest.raises(OAuthUnavailableError, match="unreachable"):
        await client.revoke(provider_key="google_drive", token="t", token_type_hint="access_token")

    seen = _patch_transport(monkeypatch, lambda r: httpx.Response(200))
    await client.revoke(provider_key="notion", token="t", token_type_hint="access_token")
    assert str(seen[0].url) == "https://api.notion.com/v1/oauth/revoke"
    assert seen[0].headers["authorization"].startswith("Basic ")
    assert json.loads(seen[0].content) == {"token": "t"}


@pytest.mark.asyncio
async def test_revoke_as_miro_asks_for_it(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _patch_transport(monkeypatch, lambda r: httpx.Response(204))
    await _client("miro").revoke(provider_key="miro", token="t", token_type_hint="access_token")
    assert str(seen[0].url) == "https://api.miro.com/v2/oauth/revoke"
    assert json.loads(seen[0].content) == {
        "accessToken": "t",
        "clientId": "cid",
        "clientSecret": "csecret",
    }


def test_default_registry_and_timeout_fallbacks() -> None:
    client = HttpOAuthTokenClient(client_settings=[])
    assert isinstance(client.provider_registry, ProviderRegistry)
    assert client.timeout_seconds > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["confluence", "jira", "notion"])
async def test_documented_json_bodies_for_sign_in_and_refresh(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, key: str
) -> None:
    caplog.set_level("DEBUG")
    seen = _patch_transport(monkeypatch, lambda r: httpx.Response(200, json={"access_token": "at"}))
    await _client(key).exchange_code(
        provider_key=key, code="c0de", redirect_uri="https://x/cb", scopes=["a"]
    )
    await _client(key).refresh(provider_key=key, refresh_token="old-value", scopes=["a"])
    login = {} if key == "notion" else {"client_id": "cid", "client_secret": "csecret"}
    assert [json.loads(request.content) for request in seen] == [
        {
            "grant_type": "authorization_code",
            "code": "c0de",
            "redirect_uri": "https://x/cb",
            **login,
        },
        {"grant_type": "refresh_token", "refresh_token": "old-value", **login},
    ]
    assert {request.headers["content-type"] for request in seen} == {"application/json"}
    assert ("notion-version" in seen[0].headers) == (key == "notion")
    assert not any(value in caplog.text for value in ("csecret", "c0de", "old-value"))


@pytest.mark.parametrize("key", [row.key for row in default_provider_registry.list()])
def test_form_bodies_stay_the_default(key: str) -> None:
    oauth = default_provider_registry.require(key).oauth
    documented = {"confluence", "jira", "notion"}
    if oauth is not None:
        assert (oauth.token_request_format == "json") == (key in documented)
