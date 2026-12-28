"""A source with account links, without a network: its sign-in page, token address and "me"."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import ConnectorOAuthClientSettings
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.account_link import ProviderAccountLink
from app.domains.connectors.schemas.connectors import (
    ProviderCapabilities,
    ProviderOAuthConfig,
    ProviderRegistration,
)
from app.domains.connectors.schemas.credentials import OAuthCredentialPayload
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services.account_link import AccountLinkService
from app.domains.connectors.services.connector_service import ConnectorPlatformService
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.domains.connectors.services.oauth_http_client import HttpOAuthTokenClient
from app.domains.connectors.services.oauth_lifecycle import ConnectorOAuthLifecycleService
from app.domains.connectors.services.provider_adapter import SyncAdapterRegistry
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.domains.connectors.services.setup import ConnectorSetupService
from app.interfaces.http import connector_account_links as http
from app.interfaces.http import connectors as connectors_http
from app.models.connector import ConnectorConnection
from app.models.connector_account_link import ConnectorAccountLink
from app.models.enums import ConnectorAuthType
from app.models.usage import AuditLog
from tests.test_oauth_http_client_cov import _patch_transport

BASE = "/api/v1/connectors"
CLIENT = ConnectorOAuthClientSettings(
    provider_key="demo", client_id="cid", client_secret="placeholder-client-secret"
)
CONNECTION_TOKEN = "connection-access-token"
MEMBER_TOKEN = "member-access-token"
MEMBER_REFRESH = "member-refresh-token"
OAUTH = ProviderOAuthConfig(
    authorization_endpoint="https://{host}.demo.test/authorize",
    token_endpoint="https://{host}.demo.test/token",
    revoke_endpoint="https://{host}.demo.test/revoke",
    default_scopes=("read", "offline"),
    required_scopes=("read",),
    optional_scopes=("offline",),
    additional_authorization_params={"prompt": "consent"},
    use_pkce=True,
    endpoint_params={"host": r"[a-z]{1,20}"},
    exchange_sends=("scope", "state"),
)

LINK = ProviderAccountLink(scopes=("who",))


@dataclass
class DemoAdapter(FakeProviderAdapter):
    account: str | None = "u-ann"
    # The account the connections signed in with.
    connected: str | Exception | None = "u-sync"
    error: Exception | None = None
    values: dict[str, str] = field(default_factory=dict)
    values_error: Exception | None = None
    read: list[dict[str, Any]] = field(default_factory=list)

    async def account_link_values(self, *, decrypted_credential: dict) -> dict[str, str]:
        assert decrypted_credential["access_token"] != MEMBER_TOKEN
        if self.values_error is not None:
            raise self.values_error
        return self.values

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        if not sign_in:
            assert decrypted_credential["access_token"] != MEMBER_TOKEN
            if isinstance(self.connected, Exception):
                raise self.connected
            return self.connected
        self.read.append({"credential": decrypted_credential, "sign_in": sign_in})
        if self.error is not None:
            raise self.error
        return self.account


@dataclass
class Demo:
    """The provider and the service that talks to it."""

    adapter: DemoAdapter = field(default_factory=DemoAdapter)
    link: ProviderAccountLink | None = field(default_factory=lambda: LINK)
    oauth: ProviderOAuthConfig = field(default_factory=lambda: OAUTH)
    clients: list[ConnectorOAuthClientSettings] = field(default_factory=lambda: [CLIENT])
    token_answer: Callable[[httpx.Request], httpx.Response] | None = None
    revoke_status: int = 200
    tenant: str | None = "t-1"
    has_token_client: bool = True
    requests: list[httpx.Request] = field(default_factory=list)

    @property
    def registry(self) -> ProviderRegistry:
        registry = ProviderRegistry()
        registry.register(
            ProviderRegistration(
                key="demo",
                display_name="Demo",
                capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.oauth2),
                oauth=self.oauth,
                account_link=self.link,
                reports_access=True,
            )
        )
        return registry

    @property
    def lifecycle(self) -> ConnectorOAuthLifecycleService:
        repository, registry = ConnectorRepository(), self.registry
        client = HttpOAuthTokenClient(provider_registry=registry, client_settings=self.clients)
        return ConnectorOAuthLifecycleService(
            repository=repository,
            platform_service=ConnectorPlatformService(
                repository=repository, provider_registry=registry
            ),
            provider_registry=registry,
            token_client=client if self.has_token_client else None,
            oauth_client_settings=self.clients,
        )

    def service(self) -> AccountLinkService:
        adapters = SyncAdapterRegistry()
        adapters.register("demo", self.adapter)
        setup = ConnectorSetupService(provider_registry=self.registry, adapter_registry=adapters)
        return AccountLinkService(setup=setup, lifecycle=self.lifecycle)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if request.url.path == "/me":
            return httpx.Response(200, json={"tenant": {"id": self.tenant}})
        if request.url.path == "/revoke":
            return httpx.Response(self.revoke_status)
        if self.token_answer is not None:
            return self.token_answer(request)
        return httpx.Response(
            200, json={"access_token": MEMBER_TOKEN, "refresh_token": MEMBER_REFRESH}
        )

    def forms(self, path: str) -> list[dict[str, str]]:
        return [
            {key: values[0] for key, values in parse_qs(request.content.decode()).items()}
            for request in self.requests
            if request.url.path == path
        ]

    async def connect(
        self,
        session: AsyncSession,
        *,
        organization_id: UUID,
        user_id: UUID | None = None,
        name: str = "Demo source",
        host: str = "acme",
        policy: str = "enforced",
    ) -> ConnectorConnection:
        """A connection somebody signed in."""
        platform = ConnectorPlatformService(provider_registry=self.registry)
        connection: ConnectorConnection = await platform.create_connection(
            session,
            organization_id=organization_id,
            provider_key="demo",
            display_name=name,
            created_by_user_id=user_id,
            auth_config={"provider_key": "demo"},
        )
        connection.source_access_policy = policy
        await self.sign_in(session, connection, host=host)
        await session.commit()
        return connection

    async def sign_in(
        self, session: AsyncSession, connection: ConnectorConnection, *, host: str = "acme"
    ) -> None:
        await ConnectorCredentialVault().store(
            session,
            connection=connection,
            payload=OAuthCredentialPayload(access_token=CONNECTION_TOKEN),
            metadata={"provider_key": "demo", "host": host, "projects": ["one"]},
        )


def query_of(url: str) -> dict[str, str]:
    return {key: values[0] for key, values in parse_qs(urlsplit(url).query).items()}


async def start(client: AsyncClient, headers: dict[str, str], connection_id: UUID) -> str:
    """Start a sign-in and return its state."""
    answer = await client.post(f"{BASE}/{connection_id}/account-link", headers=headers)
    assert answer.status_code == 200, answer.text
    return query_of(answer.json()["authorization_url"])["state"]


async def finish(
    client: AsyncClient, headers: dict[str, str], state: str, code: str | None = "code-1"
) -> httpx.Response:
    return await client.post(
        f"{BASE}/account-links/complete", headers=headers, json={"state": state, "code": code}
    )


async def link(client: AsyncClient, headers: dict[str, str], connection_id: UUID) -> httpx.Response:
    return await finish(client, headers, await start(client, headers, connection_id))


def code_of(answer: httpx.Response) -> tuple[int, str]:
    return answer.status_code, answer.json()["detail"]["code"]


@pytest.fixture
def demo(monkeypatch: pytest.MonkeyPatch) -> Demo:
    source = Demo()
    monkeypatch.setattr(http, "_links", lambda: source.service())
    monkeypatch.setattr(connectors_http, "_service", lambda: source.lifecycle)
    _patch_transport(monkeypatch, source.answer)
    return source


async def stored_links(session: AsyncSession) -> list[tuple[Any, str]]:
    rows = await session.scalars(select(ConnectorAccountLink))
    return [(row.user_id, row.provider_user_id) for row in rows]


async def audits(session: AsyncSession) -> list[tuple[str, dict[str, Any]]]:
    rows = await session.scalars(
        select(AuditLog).where(AuditLog.action.like("connector.account.%"))
    )
    return [(row.action, row.metadata_json) for row in rows]


async def database_text(session: AsyncSession) -> str:
    names = (await session.execute(text("SELECT name FROM sqlite_master WHERE type='table'"))).all()
    found = [
        str((await session.execute(text(f'SELECT * FROM "{name}"'))).all()) for (name,) in names
    ]
    return "".join(found)
