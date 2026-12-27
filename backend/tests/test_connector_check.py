"""Check connection: signs in, lists, reads, stores nothing, and answers without content."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.connectors.repositories.connectors import ConnectorRepository
from app.domains.connectors.schemas.connectors import (
    NormalizedExternalItem,
    ProviderCapabilities,
    ProviderRegistration,
)
from app.domains.connectors.schemas.credentials import OAuthCredentialPayload
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services.credential_vault import ConnectorCredentialVault
from app.domains.connectors.services.oauth_lifecycle import (
    OAuthRefreshError,
    OAuthRefreshUnavailableError,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    ItemPage,
    SyncAdapterRegistry,
)
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.interfaces.http import connector_setup, connectors
from app.models.connector import ConnectorConnection, ExternalItem, ExternalSource
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun
from app.models.document import Document
from app.models.enums import ConnectorAuthType, ExternalItemType, OrganizationRole
from tests.connector_sync_support import PROVIDER_KEY, seed_tenant
from tests.cov_http3_support import cov_client, seed_principal, seed_user  # noqa: F401

pytestmark = pytest.mark.asyncio

REGISTRATION = ProviderRegistration(
    key=PROVIDER_KEY,
    display_name="Demo",
    capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.oauth2),
    config_schema={
        "type": "object",
        "required": ["rooms"],
        "properties": {"rooms": {"type": "array", "title": "Rooms", "items": {"type": "string"}}},
    },
    source_field="rooms",
)


class CheckAdapter(FakeProviderAdapter):
    def __init__(self) -> None:
        super().__init__()
        self.pages: list[Any] = [ItemPage(items=[], has_more=False)]
        self.file: Any = (b"private text", "a.txt", "text/plain")
        self.asked: list[dict[str, Any]] = []

    async def list_items(self, **kwargs: Any) -> ItemPage:
        self.asked.append(kwargs)
        page = self.pages[min(len(self.asked), len(self.pages)) - 1]
        if isinstance(page, Exception):
            raise page
        if page == "never":
            await asyncio.sleep(60)
        return page  # type: ignore[no-any-return]

    async def download_file_content(self, **kwargs: Any) -> Any:
        if isinstance(self.file, Exception):
            raise self.file
        return self.file


def item(kind: ExternalItemType = ExternalItemType.wiki_page) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=uuid4(),
        provider_key=PROVIDER_KEY,
        provider_item_id="secret-id",
        item_type=kind,
        title="Private title",
        source_url="https://example.test/x",
        content_hash="a" * 64,
        updated_at=datetime.now(UTC),
        sync_version=1,
    )


def page(*items: NormalizedExternalItem, following: dict | None = None) -> ItemPage:
    return ItemPage(items=list(items), next_cursor=following, has_more=following is not None)


@pytest.fixture
async def check(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Any]:
    providers, adapters, adapter = ProviderRegistry(), SyncAdapterRegistry(), CheckAdapter()
    providers.register(REGISTRATION)
    adapters.register(PROVIDER_KEY, adapter)
    service = connectors._setup_service
    monkeypatch.setattr(service, "provider_registry", providers)
    monkeypatch.setattr(service, "adapter_registry", adapters)
    lifecycle = SimpleNamespace(get_valid_oauth_payload=AsyncMock())
    monkeypatch.setattr(connector_setup, "_service", lambda: lifecycle)
    tenant = await seed_tenant(db_session)
    connection = await db_session.get_one(ConnectorConnection, tenant.connection_id)
    vault = ConnectorCredentialVault(repository=ConnectorRepository(), cipher=service.vault.cipher)

    async def sign_in(metadata: dict[str, Any]) -> None:
        payload = OAuthCredentialPayload(access_token="secret-token")
        await vault.store(db_session, connection=connection, payload=payload, metadata=metadata)
        await db_session.commit()

    await sign_in({"rooms": ["R1"]})
    _, headers = await seed_user(db_session, SimpleNamespace(id=tenant.org_id))  # type: ignore[arg-type]
    yield SimpleNamespace(
        tenant=tenant,
        headers=headers,
        adapter=adapter,
        lifecycle=lifecycle,
        sign_in=sign_in,
        url=f"/api/v1/connectors/{tenant.connection_id}/check",
    )


async def ask(client: AsyncClient, check: Any) -> tuple[bool, dict[str, tuple[str, str]]]:
    response = await client.post(check.url, headers=check.headers)
    assert response.status_code == 200, response.text
    for secret in ("secret-token", "secret-id", "Private title", "private text"):
        assert secret not in response.text
    body = response.json()
    return body["ok"], {step["name"]: (step["status"], step["code"]) for step in body["steps"]}


async def test_a_working_connection_stores_nothing(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    check: Any,
) -> None:
    folder = item(ExternalItemType.folder)
    check.adapter.pages = [page(following={"p": 2}), page(folder, item())]
    assert await ask(cov_client, check) == (
        True,
        {
            "sign_in": ("ok", "signed_in"),
            "list": ("ok", "items_found"),
            "read": ("ok", "item_read"),
        },
    )
    assert [call["cursor"] for call in check.adapter.asked] == [{}, {"p": 2}]
    for model in (ExternalItem, ConnectorSyncRun, Document):
        assert await db_session.scalar(select(func.count()).select_from(model)) == 0


async def test_the_first_schedule_names_the_source(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    check: Any,
) -> None:
    source = ExternalSource(
        organization_id=check.tenant.org_id,
        connection_id=check.tenant.connection_id,
        provider_source_id="R1",
        name="General",
        source_type="room",
    )
    db_session.add(source)
    await db_session.flush()
    job = await db_session.get_one(ConnectorSyncJob, check.tenant.job_id)
    job.external_source_id = source.id
    await db_session.commit()
    await ask(cov_client, check)
    assert check.adapter.asked[0]["provider_source_id"] == "R1"


@pytest.mark.parametrize(
    ("pages", "file", "expected"),
    [
        ([page()], None, ("nothing_found", "skipped", "nothing_to_read")),
        # Pages without items and without an end: the check stops after a few.
        (
            [page(following={"p": n}) for n in range(9)],
            None,
            ("nothing_found", "skipped", "nothing_to_read"),
        ),
        ([page(item())], ConnectorContentError("x"), ("items_found", "ok", "item_not_readable")),
    ],
)
async def test_nothing_to_read_is_no_problem(
    cov_client: AsyncClient,  # noqa: F811
    check: Any,
    pages: list[Any],
    file: Any,
    expected: tuple[str, str, str],
) -> None:
    check.adapter.pages, check.adapter.file = pages, file
    ok, steps = await ask(cov_client, check)
    assert ok and (steps["list"][1], *steps["read"]) == expected
    assert len(check.adapter.asked) <= 3


@pytest.mark.parametrize(
    ("answer", "code"),
    [
        (ConnectorAuthError("no"), "auth_error"),
        (ConnectorRateLimitError("slow", retry_after_seconds=5), "rate_limit"),
        (ConnectorProviderUnavailableError("down"), "source_unavailable"),
        (RuntimeError("https://host/?token=secret-token"), "sync_error"),
        ("never", "source_timeout"),
    ],
)
async def test_a_failed_listing_says_why(
    cov_client: AsyncClient,  # noqa: F811
    check: Any,
    monkeypatch: pytest.MonkeyPatch,
    answer: Any,
    code: str,
) -> None:
    monkeypatch.setattr(settings, "connector_check_timeout_seconds", 0.05)
    check.adapter.pages = [answer]
    ok, steps = await ask(cov_client, check)
    assert not ok
    assert steps["list"] == ("failed", code) and steps["read"] == ("skipped", "not_reached")


async def test_a_failed_read_says_why(
    cov_client: AsyncClient,  # noqa: F811
    check: Any,
) -> None:
    check.adapter.pages, check.adapter.file = [page(item())], ConnectorAuthError("no")
    ok, steps = await ask(cov_client, check)
    assert not ok and steps["read"] == ("failed", "auth_error")


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (OAuthRefreshUnavailableError("x"), "source_unavailable"),
        (OAuthRefreshError("x"), "auth_error"),
    ],
)
async def test_a_failed_sign_in_says_why(
    cov_client: AsyncClient,  # noqa: F811
    check: Any,
    error: Exception,
    code: str,
) -> None:
    check.lifecycle.get_valid_oauth_payload.side_effect = error
    ok, steps = await ask(cov_client, check)
    assert not ok and steps["sign_in"] == ("failed", code)
    assert steps["list"] == ("skipped", "not_reached") and check.adapter.asked == []


async def test_a_connection_without_a_choice_is_not_asked(
    cov_client: AsyncClient,  # noqa: F811
    check: Any,
) -> None:
    await check.sign_in({})
    assert (await ask(cov_client, check))[1]["sign_in"] == ("failed", "setup_incomplete")


async def test_only_admins_of_the_organization_can_check(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    check: Any,
) -> None:
    other = await seed_tenant(db_session)
    _, stranger = await seed_user(db_session, SimpleNamespace(id=other.org_id))  # type: ignore[arg-type]
    organization = SimpleNamespace(id=check.tenant.org_id)
    _, member = await seed_user(db_session, organization, role=OrganizationRole.member)  # type: ignore[arg-type]
    assert (await cov_client.post(check.url, headers=member)).status_code == 403
    assert (await cov_client.post(check.url)).status_code == 401
    assert (await cov_client.post(check.url, headers=stranger)).status_code == 404
    assert check.adapter.asked == []


async def test_removed_schedules_do_not_name_the_source(
    cov_client: AsyncClient,  # noqa: F811
    db_session: AsyncSession,
    check: Any,
) -> None:
    await db_session.execute(update(ConnectorSyncJob).values(status="disabled"))
    await db_session.commit()
    assert (await ask(cov_client, check))[0]
    assert check.adapter.asked[0]["provider_source_id"] is None
