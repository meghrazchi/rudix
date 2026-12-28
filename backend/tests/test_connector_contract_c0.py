"""Shared base of the connector expansion: access, discovery, sign-in hosts, text layout."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from types import ModuleType, SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import MagicMock

import httpx
import pytest
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ConnectorOAuthClientSettings
from app.domains.connectors import provider_discovery
from app.domains.connectors.providers import register_plugins
from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.access import (
    AccessPrincipal,
    GroupMembers,
    ItemAccess,
    ItemAccessMode,
)
from app.domains.connectors.schemas.connectors import ProviderOAuthConfig
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services import oauth_http_client
from app.domains.connectors.services.oauth_http_client import HttpOAuthTokenClient
from app.domains.connectors.services.oauth_lifecycle import OAuthLifecycleError, find_oauth_client
from app.domains.connectors.services.provider_adapter import SyncAdapterRegistry


def test_access_digest_ignores_order_and_duplicates() -> None:
    ann, bob = AccessPrincipal.user("1", " Ann@Example.com "), AccessPrincipal.user("2")
    team = AccessPrincipal.group("g")
    first = ItemAccess.restricted([ann, bob, team])
    second = ItemAccess.restricted([team, AccessPrincipal.user("1"), bob, ann])
    assert ann.email == "ann@example.com"
    assert first == second
    assert first.digest() == second.digest()
    assert first.digest() != ItemAccess.restricted([ann, team]).digest()
    assert len({ItemAccess.public().digest(), ItemAccess.unknown().digest()}) == 2


def test_narrowed_access_allows_what_both_allow() -> None:
    ann, bob = AccessPrincipal.user("1"), AccessPrincipal.user("2")
    known_ann = AccessPrincipal.user("1", "ann@example.com")
    public, unknown = ItemAccess.public(), ItemAccess.unknown()
    both, one = ItemAccess.restricted([ann, bob]), ItemAccess.restricted([known_ann])
    for access in (public, both, one):
        assert access.narrowed_by(unknown) == unknown.narrowed_by(access) == unknown
        assert access.narrowed_by(public) == public.narrowed_by(access) == access
        assert access.narrowed_by(access) == access
    assert both.narrowed_by(one) == ItemAccess.restricted([ann])
    # A person and a group with the same id are not the same.
    group = ItemAccess.restricted([AccessPrincipal.group("1")])
    assert group.narrowed_by(both) == ItemAccess.restricted([])


async def test_an_item_without_stored_access_is_closed() -> None:
    session = MagicMock(spec=AsyncSession)
    assert await ItemAccessRepository().stored_access(session, None) == ItemAccess.unknown()


def test_access_rejects_contradictions() -> None:
    with pytest.raises(ValidationError):
        ItemAccess(mode=ItemAccessMode.public_in_source, readers=(AccessPrincipal.user("1"),))
    with pytest.raises(ValidationError):
        AccessPrincipal(kind="group", provider_id="g", email="a@example.com")
    with pytest.raises(ValidationError):
        AccessPrincipal.user("  ")
    with pytest.raises(ValidationError):
        GroupMembers(group_id="g", members=(AccessPrincipal.group("nested"),))


def test_discovery_finds_only_packages_with_the_module(
    tmp_path: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("beta", "alpha", "without"):
        (tmp_path / name).mkdir()
    (tmp_path / "beta" / "plugin.py").touch()
    (tmp_path / "alpha" / "plugin.py").touch()
    monkeypatch.setattr(provider_discovery, "_DIRECTORY", tmp_path)
    monkeypatch.setattr(provider_discovery, "import_module", lambda path: ModuleType(path))
    found = [module.__name__ for module in provider_discovery.discover_provider_modules("plugin")]
    assert found == [
        "app.domains.connectors.providers.alpha.plugin",
        "app.domains.connectors.providers.beta.plugin",
    ]


async def test_adapters_have_safe_defaults() -> None:
    adapter = FakeProviderAdapter()
    assert await adapter.fetch_group_members(group_ids=["g"], decrypted_credential={}) == []
    page = await adapter.discover_sources(decrypted_credential={})
    assert (page.sources, page.next_cursor) == ([], None)


OAUTH = ProviderOAuthConfig(
    authorization_endpoint="https://{site}.example.com/authorize",
    token_endpoint="https://{site}.example.com/token",
    revoke_endpoint="https://{site}.example.com/revoke",
    endpoint_params={"site": "[a-z0-9-]{1,63}"},
    token_metadata_fields={"team_id": "team.id", "missing": "team.none.deeper"},
    account_id_field="team.id",
)


def test_endpoint_accepts_only_a_matching_value() -> None:
    endpoint = OAUTH.token_endpoint
    assert OAUTH.resolve_endpoint(endpoint, {"site": "acme"}) == "https://acme.example.com/token"
    assert OAUTH.resolve_endpoint("https://fixed.example.com", None) == "https://fixed.example.com"
    for bad in ("evil.com/", "a.b", "", "acme\n", "A" * 70):
        config = {"site": bad if bad != "acme\n" else "ac\nme"}
        with pytest.raises(ValueError, match="site"):
            OAUTH.resolve_endpoint(endpoint, config)


class _Client:
    """Stands in for ``httpx.AsyncClient`` and records the posts."""

    posts: ClassVar[list[tuple[str, dict[str, Any], dict[str, str]]]] = []
    answer: ClassVar[dict[str, Any]] = {}

    def __init__(self, **_: Any) -> None: ...

    async def __aenter__(self) -> _Client:
        return self

    async def __aexit__(self, *_: Any) -> None: ...

    async def post(
        self, url: str, *, data: dict[str, Any], headers: dict[str, str] | None = None
    ) -> httpx.Response:
        self.posts.append((url, data, headers or {}))
        return httpx.Response(200, json=self.answer, request=httpx.Request("POST", url))

    def build_request(self, method: str, url: str, **kwargs: Any) -> httpx.Request:
        return httpx.Request(method, url, **kwargs)

    async def send(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        self.posts.append(
            (str(request.url), {"method": request.method, "body": body}, dict(request.headers))
        )
        return httpx.Response(200, request=request)


@pytest.fixture
def token_client(monkeypatch: pytest.MonkeyPatch) -> HttpOAuthTokenClient:
    _Client.posts = []
    monkeypatch.setattr(oauth_http_client.httpx, "AsyncClient", _Client)
    registry = SimpleNamespace(require=lambda key: SimpleNamespace(key=key, oauth=OAUTH))
    client = ConnectorOAuthClientSettings(
        provider_key="demo", client_id="id", client_secret="placeholder"
    )
    return HttpOAuthTokenClient(provider_registry=registry, client_settings=[client])  # type: ignore[arg-type]


async def test_token_calls_use_the_customer_host(token_client: HttpOAuthTokenClient) -> None:
    _Client.answer = {"access_token": "t", "team": {"id": 42}, "metadata": "ignored"}
    config = {"site": "acme"}
    token = await token_client.exchange_code(
        provider_key="demo", code="c", redirect_uri="https://r", scopes=[], config=config
    )
    await token_client.refresh(provider_key="demo", refresh_token="r", scopes=[], config=config)
    await token_client.revoke(
        provider_key="demo", token="t", token_type_hint="access_token", config=config
    )
    assert token.metadata == {"team_id": "42"}
    assert token.provider_account_id == "42"
    assert [url for url, _, _ in _Client.posts] == [
        "https://acme.example.com/token",
        "https://acme.example.com/token",
        "https://acme.example.com/revoke",
    ]
    assert _Client.posts[0][2]["Accept"] == "application/json"


async def test_token_errors(token_client: HttpOAuthTokenClient) -> None:
    _Client.answer = {"ok": False, "error": "invalid_code"}
    call = {"provider_key": "demo", "code": "c", "redirect_uri": "https://r", "scopes": []}
    with pytest.raises(OAuthLifecycleError, match="invalid_code"):
        await token_client.exchange_code(**call, config={"site": "acme"})
    with pytest.raises(OAuthLifecycleError, match="site"):
        await token_client.exchange_code(**call, config={"site": "evil.com/x"})


def test_atlassian_products_share_one_client() -> None:
    shared = ConnectorOAuthClientSettings(
        provider_key="atlassian", client_id="a", client_secret="placeholder"
    )
    own = ConnectorOAuthClientSettings(
        provider_key="jira", client_id="j", client_secret="placeholder"
    )
    assert find_oauth_client([shared], "Jira ") is shared
    assert find_oauth_client([shared, own], "jira") is own
    assert find_oauth_client([shared], "slack") is None


def test_document_layout_is_stable() -> None:
    start = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    later = (start + timedelta(minutes=5)).astimezone(timezone(timedelta(hours=2)))
    entries = [
        Entry("Bo", "Second \r\nline", later),
        Entry("Ann", "First", start),
        Entry("Bot", "  ", start),
    ]
    text = render_document(" Title ", fields={"Status": "Open", "Owner": None}, entries=entries)
    assert text == (
        "Title\n\nStatus: Open\n\nAnn (2026-12-01 10:00 UTC):\nFirst\n\n"
        "Bo (2026-12-01 10:05 UTC):\nSecond\nline\n"
    )
    assert render_document("T", body=" text ") == "T\n\ntext\n"


def test_plugins_are_registered_under_their_key() -> None:
    module, registry = ModuleType("demo"), SyncAdapterRegistry()
    module.PROVIDER_KEY, module.ADAPTER = "demo", FakeProviderAdapter()  # type: ignore[attr-defined]
    register_plugins(registry, [module])
    assert registry.require("demo") is module.ADAPTER
