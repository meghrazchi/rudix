"""Runs connectors the way production does: real rows, real encryption, real engine.

Only three things are not real: the network (``wire``), the object storage (a dict), and the
broker. Waiting is virtual.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import pkgutil
import shutil
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import cache
from importlib import import_module
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import aiosqlite
import pytest
from pydantic import SecretStr
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import ConnectorOAuthClientSettings, settings
from app.domains.connectors import providers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services import ingestion_bridge as bridge_module
from app.domains.connectors.services.ingestion_bridge import ConnectorIngestionBridge
from app.domains.connectors.services.key_sign_in import KeySignInService
from app.domains.connectors.services.oauth_http_client import HttpOAuthTokenClient
from app.domains.connectors.services.oauth_lifecycle import ConnectorOAuthLifecycleService
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderAdapter,
    SyncAdapterRegistry,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup import ConnectorSetupService
from app.domains.connectors.services.setup_schema import MUST_CHOOSE
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.domains.documents.services.malware_scan import MalwareScanResult, MalwareScanService
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_access import (
    ExternalGroupMember,
    ExternalItemAccess,
    ExternalItemReader,
    ExternalPrincipal,
)
from app.models.connector_source import SourceDocument
from app.models.connector_sync import ConnectorSyncRun
from app.models.document import Document
from app.models.organization import Organization
from app.models.organization_member import OrganizationMember
from app.models.outbox import OutboxMessage
from app.models.user import User
from app.shared.crypto import credential_cipher
from tests.conftest import _configure_sqlite_connection
from tests.connector_simulation.oauth import CLIENT_ID, CLIENT_SECRET, REDIRECT_URI
from tests.connector_simulation.service import NOT_REPORTED, PUBLIC, UNKNOWN, Service
from tests.connector_simulation.wire import Hung, Internet, install
from tests.connector_sync_support import _manual_transactions

MAX_PAGES = 60

_REAL_SLEEP = asyncio.sleep
_BEGIN = "BEGIN IMMEDIATE"
_IN_THREAD = aiosqlite.Connection._execute


class Stopped(BaseException):
    """The worker process ends here: nothing can catch it."""


class WatchedAdapter(ConnectorProviderAdapter):
    """The production adapter, with every page and download counted."""

    def __init__(self, adapter: ConnectorProviderAdapter) -> None:
        self.adapter = adapter
        self.listing_may_omit = adapter.listing_may_omit  # type: ignore[misc]
        self.download_needs_metadata = adapter.download_needs_metadata  # type: ignore[misc]
        self.rechecks_access = adapter.rechecks_access  # type: ignore[misc]
        self.pages = 0
        self.downloads: list[str] = []
        self.stop_before_page = 0
        # Runs once, before the first download of this item.
        self.meanwhile: tuple[str, Callable[[], None]] | None = None

    async def _page(self, name: str, kwargs: dict[str, Any]) -> Any:
        self.pages += 1
        if self.pages == self.stop_before_page:
            raise Stopped
        if self.pages > MAX_PAGES:
            raise Hung("the sync never stops paging")
        kwargs["cursor"] = json.loads(json.dumps(kwargs["cursor"]))
        return await getattr(self.adapter, name)(**kwargs)

    async def list_items(self, **kwargs: Any) -> Any:
        return await self._page("list_items", kwargs)

    async def delta_sync(self, **kwargs: Any) -> Any:
        return await self._page("delta_sync", kwargs)

    async def download_file_content(self, **kwargs: Any) -> Any:
        self.downloads.append(kwargs["provider_item_id"])
        if self.meanwhile and self.meanwhile[0] == kwargs["provider_item_id"]:
            happens, self.meanwhile = self.meanwhile[1], None
            self.forget()  # so that a text kept from the listing is read again
            happens()
        return await self.adapter.download_file_content(**kwargs)

    async def find_gone(self, **kwargs: Any) -> Any:
        return await self.adapter.find_gone(**kwargs)

    async def fetch_group_members(self, **kwargs: Any) -> Any:
        return await self.adapter.fetch_group_members(**kwargs)

    async def fetch_item_access(self, **kwargs: Any) -> Any:
        return await self.adapter.fetch_item_access(**kwargs)

    async def discover_sources(self, **kwargs: Any) -> Any:
        return await self.adapter.discover_sources(**kwargs)

    def forget(self) -> None:
        """What a new worker process does not have."""
        _clear_memory(self.adapter, 0)


def _clear_memory(value: Any, depth: int) -> None:
    if isinstance(value, ScopedMemory):
        value._entries.clear()
    elif depth < 4 and hasattr(value, "__dict__"):
        for inner in vars(value).values():
            _clear_memory(inner, depth + 1)


@dataclass
class Tenant:
    service: Service
    org_id: UUID
    user_id: UUID
    connection_id: UUID
    adapter: WatchedAdapter


@dataclass
class Held:
    """What Rudix holds about one live item."""

    title: str
    readers: frozenset[str] | str
    content: bytes | None
    row: tuple[Any, ...]


@dataclass
class World:
    sessions: async_sessionmaker[AsyncSession]
    internet: Internet
    engine: ConnectorSyncEngine
    lifecycle: ConnectorOAuthLifecycleService
    setup: ConnectorSetupService
    adapters: dict[str, WatchedAdapter]
    storage: dict[str, bytes] = field(default_factory=dict)

    async def connect(self, service: Service, *, code: str = "", choose: bool = True) -> Tenant:
        """Organization, sign-in in the browser, and the choices of the setup page."""
        self.internet.peers.append(service)
        async with self.sessions() as session, session.begin():
            org = Organization(name=service.name, slug=f"sim-{uuid4().hex[:10]}")
            session.add(org)
            await session.flush()
            user = User(
                organization_id=org.id,
                external_auth_id=f"sim-{uuid4()}",
                email=f"{uuid4().hex[:8]}@rudix.example.test",
            )
            session.add(user)
            await session.flush()
            session.add(OrganizationMember(organization_id=org.id, user_id=user.id, role="admin"))
        connection_id = await self._sign_in(service, org.id, user.id, code=code)
        if not choose:
            return Tenant(service, org.id, user.id, connection_id, self.adapters[service.key])
        async with self.sessions() as session, session.begin():
            await self.setup.change(
                session,
                organization_id=org.id,
                connection_id=connection_id,
                user_id=user.id,
                settings=dict(service.settings),
            )
            assert await self.setup.is_complete(
                session, organization_id=org.id, connection_id=connection_id
            ), "setup is not complete"
        return Tenant(service, org.id, user.id, connection_id, self.adapters[service.key])

    async def _sign_in(
        self,
        service: Service,
        org_id: UUID,
        user_id: UUID,
        *,
        code: str = "",
        connection_id: UUID | None = None,
    ) -> UUID:
        """In the browser, or with the key the provider's page asks for."""
        if default_provider_registry.require(service.key).sign_in is not None:
            return await self._type_key(service, org_id, user_id, code, connection_id)
        async with self.sessions() as session, session.begin():
            started = await self.lifecycle.begin_connect(
                session,
                organization_id=org_id,
                provider_key=service.key,
                redirect_uri=REDIRECT_URI,
                requested_scopes=service.requested_scopes,
                user_id=user_id,
                connection_id=connection_id,
                config=dict(service.connect),
            )
        state, right_code = service.auth.approve(started.authorization_url)
        async with self.sessions() as session, session.begin():
            connection = await self.lifecycle.complete_callback_public(
                session, state=state, code=code or right_code
            )
            return connection.id

    async def _type_key(
        self,
        service: Service,
        org_id: UUID,
        user_id: UUID,
        wrong: str,
        connection_id: UUID | None,
    ) -> UUID:
        sign_in = default_provider_registry.require(service.key).sign_in
        assert sign_in is not None
        keys = KeySignInService(setup=self.setup, planner=self.engine.planner)
        fields = {name: SecretStr(value) for name, value in service.key_fields(wrong).items()}
        async with self.sessions() as session:
            if connection_id is not None:
                await keys.reconnect(
                    session,
                    organization_id=org_id,
                    user_id=user_id,
                    connection_id=connection_id,
                    credentials=fields,
                )
                await session.commit()
                return connection_id
            connection = await keys.connect(
                session,
                organization_id=org_id,
                user_id=user_id,
                provider_key=service.key,
                credentials=fields,
                config={k: v for k, v in service.settings.items() if k in sign_in.settings},
            )
            await session.commit()
            return connection.id

    def name_token_scopes(self, key: str, scopes: list[str]) -> None:
        """The operator names the scopes of the app in ``CONNECTOR_OAUTH_CLIENTS``."""
        self.lifecycle.oauth_client_settings = [
            client.model_copy(update={"token_scopes": scopes if client.provider_key == key else []})
            for client in self.lifecycle.oauth_client_settings
        ]

    async def make_older(self, tenant: Tenant) -> None:
        """As if it was made before its connector had a list to choose from."""
        async with self.sessions() as session, session.begin():
            credential = await self.lifecycle.repository.get_current_credential(
                session, organization_id=tenant.org_id, connection_id=tenant.connection_id
            )
            assert credential is not None
            marks = dict(credential.metadata_json)
            assert marks.pop(MUST_CHOOSE) is True
            credential.metadata_json = marks

    async def sign_in_again(self, tenant: Tenant) -> None:
        tenant.service.auth.renew()
        await self._sign_in(
            tenant.service, tenant.org_id, tenant.user_id, connection_id=tenant.connection_id
        )

    # -- runs --------------------------------------------------------------------------------

    async def queue(self, tenant: Tenant, *, full: bool = False) -> UUID:
        trigger = self.engine.trigger_full_resync if full else self.engine.trigger_manual_sync
        async with self.sessions() as session, session.begin():
            run = await trigger(
                session, organization_id=tenant.org_id, connection_id=tenant.connection_id
            )
            return run.id

    async def work(self, tenant: Tenant, run_id: UUID, *, stop_before_page: int = 0) -> Any:
        """One worker task for a run. Raises ``Stopped`` where the test ends the worker."""
        tenant.adapter.pages = 0
        tenant.adapter.stop_before_page = stop_before_page
        try:
            return await self.engine.run_sync(
                self.sessions,
                sync_run_id=run_id,
                organization_id=tenant.org_id,
                lease_owner="worker",
            )
        finally:
            tenant.adapter.stop_before_page = 0

    async def sync(self, tenant: Tenant, *, full: bool = False) -> Any:
        """One run, with the waits the provider asks for, until it is over."""
        run_id = await self.queue(tenant, full=full)
        for _ in range(20):
            result = await self.work(tenant, run_id)
            if result.requeue_after_seconds is None:
                return result
            await self.internet.clock.pass_time(result.requeue_after_seconds)
        raise Hung("the run is put off again and again")

    async def sync_ok(self, tenant: Tenant, *, full: bool = False) -> Any:
        result = await self.sync(tenant, full=full)
        assert result.status == "completed", result.error_message
        return result

    async def recover(self, tenant: Tenant, *, tries: int = 3) -> Any:
        """The schedule starts a new run after a failed one."""
        for _ in range(tries):
            result = await self.sync(tenant)
            if result.status == "completed":
                return result
        raise AssertionError(f"no sync succeeds any more: {result.error_message}")

    async def run_row(self, run_id: UUID) -> ConnectorSyncRun:
        async with self.sessions() as session:
            return await session.get_one(ConnectorSyncRun, run_id)

    async def connection(self, tenant: Tenant) -> ConnectorConnection:
        async with self.sessions() as session:
            return await session.get_one(ConnectorConnection, tenant.connection_id)

    # -- what Rudix holds ------------------------------------------------------------------------

    async def held(self, tenant: Tenant) -> dict[str, Held]:
        async with self.sessions() as session:
            items = (
                await session.scalars(
                    select(ExternalItem).where(
                        ExternalItem.connection_id == tenant.connection_id,
                        ExternalItem.deleted_at.is_(None),
                    )
                )
            ).all()
            documents = {
                row[0]: (row[1], row[2])
                for row in await session.execute(
                    select(
                        SourceDocument.external_item_id,
                        Document.storage_object_key,
                        Document.id,
                    ).join(Document, Document.id == SourceDocument.document_id)
                )
            }
            sent = {
                str(row.kwargs.get("document_id"))
                for row in await session.scalars(
                    select(OutboxMessage).where(
                        OutboxMessage.organization_id == tenant.org_id,
                        OutboxMessage.task_name == "documents.process",
                    )
                )
            }
            readers = await _readers(session, tenant.connection_id)
        found = {}
        for item in items:
            key, document_id = documents.get(item.id, (None, None))
            if key:
                assert str(document_id) in sent, "a document was stored but never processed"
            found[item.provider_item_id] = Held(
                title=item.title,
                readers=readers.get(item.id, UNKNOWN),
                content=self.storage[key] if key else None,
                row=(item.title, item.content_hash, item.source_url, item.provider_parent_id, key),
            )
        return found

    async def check(self, tenant: Tenant) -> None:
        """Rudix holds exactly what the provider has, with the right readers."""
        held = await self.held(tenant)
        expected = tenant.service.expected
        assert set(held) == set(expected), (
            f"missing {sorted(set(expected) - set(held))}, "
            f"too much {sorted(set(held) - set(expected))}"
        )
        for item_id, want in expected.items():
            have = held[item_id]
            assert have.title == want.title, item_id
            if want.readers is not NOT_REPORTED:
                assert have.readers == want.readers, item_id
            else:
                assert have.readers == UNKNOWN, item_id
            assert (have.content is not None) == want.has_document, f"{item_id}: document"
            if want.content is not None:
                assert have.content == want.content, item_id
            text = (have.content or b"").decode("utf-8", "replace")
            for part in want.text:
                assert part in text, f"{item_id} lacks {part!r} in {text!r}"


async def _readers(session: Any, connection_id: UUID) -> dict[UUID, frozenset[str] | str]:
    people = {
        row.id: row
        for row in await session.scalars(
            select(ExternalPrincipal).where(ExternalPrincipal.connection_id == connection_id)
        )
    }
    members: dict[UUID, set[UUID]] = {}
    for link in await session.scalars(select(ExternalGroupMember)):
        members.setdefault(link.group_id, set()).add(link.member_id)
    names: dict[UUID, set[str]] = {}
    for reader in await session.scalars(select(ExternalItemReader)):
        if (principal := people.get(reader.principal_id)) is None:
            continue
        ids = members.get(principal.id, set()) if principal.kind == "group" else {principal.id}
        names.setdefault(reader.external_item_id, set()).update(
            people[i].email or people[i].provider_id for i in ids
        )
    found: dict[UUID, frozenset[str] | str] = {}
    for row in await session.scalars(
        select(ExternalItemAccess).where(ExternalItemAccess.connection_id == connection_id)
    ):
        if row.mode == "restricted":
            found[row.external_item_id] = frozenset(names.get(row.external_item_id, set()))
        else:
            found[row.external_item_id] = PUBLIC if row.mode == "public_in_source" else UNKNOWN
    return found


@cache
def _functions_with_default_sleep() -> list[Any]:
    """Connector code that took ``asyncio.sleep`` as a default argument when it was loaded."""
    found = []
    for info in pkgutil.walk_packages(providers.__path__, f"{providers.__name__}."):
        for owner in vars(import_module(info.name)).values():
            functions = vars(owner).values() if inspect.isclass(owner) else [owner]
            for function in functions:
                defaults = getattr(function, "__kwdefaults__", None) or {}
                if any(value is _REAL_SLEEP for value in defaults.values()):
                    found.append(function)
    return found


def _virtual_default_sleep(patch: pytest.MonkeyPatch, virtual: Any) -> None:
    for function in _functions_with_default_sleep():
        defaults = function.__kwdefaults__
        changed = {k: virtual if v is _REAL_SLEEP else v for k, v in defaults.items()}
        patch.setattr(function, "__kwdefaults__", changed)


def _begin_writing(connection: Any) -> None:
    connection.exec_driver_sql(_BEGIN)


async def _without_thread(self: Any, fn: Any, *args: Any, **kwargs: Any) -> Any:
    """Each statement at once, not by way of a thread: this halves the time of the suite.

    Only the wait for another writer keeps the thread, or the writer could not go on. When that
    wait is cancelled the thread is still in SQLite, so whatever comes next (the close) queues up
    behind it: two threads in one connection crash the interpreter.
    """
    if args[:1] != (_BEGIN,) and not getattr(self, "waits_in_thread", False):
        return fn(*args, **kwargs)
    if args[:1] != (_BEGIN,):
        return await _IN_THREAD(self, fn, *args, **kwargs)

    def begin(*args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        finally:
            self.waits_in_thread = False

    self.waits_in_thread = True
    return await _IN_THREAD(self, begin, *args, **kwargs)


@asynccontextmanager
async def open_world(
    template: Path, tmp_path: Path, patch: pytest.MonkeyPatch, keys: list[str]
) -> AsyncIterator[World]:
    internet = install(patch)
    internet.clock.install(patch)
    _virtual_default_sleep(patch, internet.clock.sleep)
    clients = [
        ConnectorOAuthClientSettings(
            provider_key=key, client_id=CLIENT_ID, client_secret=CLIENT_SECRET
        )
        for key in keys
    ]
    patch.setattr(settings, "connector_oauth_clients", clients)
    lifecycle = ConnectorOAuthLifecycleService(
        token_client=HttpOAuthTokenClient(client_settings=clients), oauth_client_settings=clients
    )
    registry = SyncAdapterRegistry()
    watched = {key: WatchedAdapter(default_sync_adapter_registry.require(key)) for key in keys}
    for key, adapter in watched.items():
        adapter.forget()
        registry.register(key, adapter)
    scanner = MagicMock(spec=MalwareScanService)
    scanner.scan_bytes = AsyncMock(return_value=MalwareScanResult(status="clean", scanner="clamav"))
    storage: dict[str, bytes] = {}

    async def store(bucket: str, key: str, content: bytes, mime_type: str) -> None:
        storage[key] = content

    patch.setattr(bridge_module, "_upload_to_storage", store)
    patch.setattr("app.application.outbox._publish", lambda *args, **kwargs: None)
    patch.setattr(settings, "connector_sync_page_size", 2)
    # Only the fingerprint is made cheap; the credential is encrypted as in production.
    patch.setattr(credential_cipher, "FINGERPRINT_ITERATIONS", 1)
    path = tmp_path / "simulation.db"
    shutil.copyfile(template, path)
    patch.setattr(aiosqlite.Connection, "_execute", _without_thread)
    database = create_async_engine(
        f"sqlite+aiosqlite:///{path}", connect_args={"check_same_thread": False}
    )
    event.listen(database.sync_engine, "connect", _configure_sqlite_connection)
    # Transactions begin at once, as on PostgreSQL, and wait for each other instead of failing:
    # SQLite cannot turn a reader into a writer after somebody else has written.
    event.listen(database.sync_engine, "connect", _manual_transactions)
    event.listen(database.sync_engine, "begin", _begin_writing)
    try:
        yield World(
            sessions=async_sessionmaker(bind=database, expire_on_commit=False),
            internet=internet,
            engine=ConnectorSyncEngine(
                adapter_registry=registry,
                ingestion_bridge=ConnectorIngestionBridge(
                    malware_scan_service=scanner, duplicate_action="warn"
                ),
                oauth_lifecycle=lifecycle,
            ),
            lifecycle=lifecycle,
            setup=ConnectorSetupService(adapter_registry=registry),
            adapters=watched,
            storage=storage,
        )
    finally:
        await database.dispose()
        for adapter in watched.values():
            adapter.forget()
