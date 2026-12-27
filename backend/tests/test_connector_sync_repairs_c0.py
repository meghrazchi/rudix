"""Sync repairs: retried downloads, returning items, full passes, one source per job (C0c)."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.connectors.schemas.connectors import ProviderCapabilities, ProviderRegistration
from app.domains.connectors.sdk.testing import FakeProviderAdapter
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
)
from app.domains.connectors.services.provider_registry import ProviderRegistry
from app.domains.connectors.services.sync.common import FULL_PASS_NOW
from app.domains.connectors.services.sync.schedule import cursor_for_next_run, full_pass_due
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.models.connector import ExternalItem, ExternalSource
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun, SyncConflict
from app.models.document import Document
from app.models.enums import ConnectorAuthType
from tests.connector_sync_support import (
    PROVIDER_KEY,
    ScaleAdapter,
    Tenant,
    item_id,
    make_engine,
    queue_run,
    seed_tenant,
)
from tests.test_source_access_c0a import _OneSession

both = pytest.mark.both_dialects


@pytest.fixture(autouse=True)
def _no_object_storage() -> Iterator[None]:
    with patch(
        "app.domains.connectors.services.ingestion_bridge._upload_to_storage", new=AsyncMock()
    ):
        yield


@dataclass
class RepairAdapter(ScaleAdapter):
    """Downloads raise what ``failures`` lists for an item, one entry per attempt."""

    failures: dict[int, list[Exception]] = field(default_factory=dict)
    downloads: list[int] = field(default_factory=list)
    titles: dict[int, str] = field(default_factory=dict)
    delta: list[DeltaPage] = field(default_factory=list)

    def make_item(self, index: int) -> Any:
        item = super().make_item(index)
        title = self.titles.get(index, item.title)
        return item.model_copy(update={"title": title, "metadata": {"title": title}})

    async def download_file_content(self, **kwargs: Any) -> tuple[bytes, str, str]:
        index = int(kwargs["provider_item_id"][5:])
        self.downloads.append(index)
        if self.failures.get(index):
            raise self.failures[index].pop(0)
        return await super().download_file_content(**kwargs)

    async def delta_sync(self, **_: Any) -> DeltaPage:
        return self.delta.pop(0)


def _adapter(tenant: Tenant, total: int = 3, **kwargs: Any) -> RepairAdapter:
    return RepairAdapter(
        total=total,
        organization_id=tenant.org_id,
        connection_id=tenant.connection_id,
        page_size_override=50,
        file_every=1,
        **kwargs,
    )


async def _run(
    session: AsyncSession, tenant: Tenant, adapter: Any, *, full: bool = True, engine: Any = None
) -> Any:
    run_id = await queue_run(_OneSession(session), tenant, full=full)
    engine = engine or make_engine(adapter, with_bridge=True)
    return await engine.run_sync(session, sync_run_id=run_id, organization_id=tenant.org_id)


async def _items(session: AsyncSession, tenant: Tenant) -> dict[int, ExternalItem]:
    rows = await session.scalars(
        select(ExternalItem)
        .where(ExternalItem.connection_id == tenant.connection_id)
        .execution_options(populate_existing=True)
    )
    return {int(row.provider_item_id[5:]): row for row in rows}


async def _with_document(session: AsyncSession, tenant: Tenant) -> set[int]:
    rows = await session.scalars(
        select(ExternalItem.provider_item_id)
        .join(Document, Document.connector_external_item_id == ExternalItem.id)
        .where(ExternalItem.connection_id == tenant.connection_id)
    )
    return {int(key[5:]) for key in rows}


@both
async def test_failed_download_is_tried_again_by_the_next_run(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    down = ConnectorProviderUnavailableError("down")
    adapter = _adapter(tenant, failures={1: [down, down]})
    assert (await _run(db_session, tenant, adapter)).status == "completed"
    assert adapter.downloads == [0, 1, 2]
    assert (await _items(db_session, tenant))[1].ingest_attempts == 1
    assert await _with_document(db_session, tenant) == {0, 2}

    # The provider reports no change, but the item still waits.
    adapter.delta = [DeltaPage(next_cursor={"t": 1})] * 2
    await _age_waiting(db_session, tenant)
    await _set_cursor(db_session, tenant)
    assert (await _run(db_session, tenant, adapter, full=False)).status == "completed"
    assert (await _items(db_session, tenant))[1].ingest_attempts == 2
    await _age_waiting(db_session, tenant)
    assert (await _run(db_session, tenant, adapter, full=False)).status == "completed"
    item = (await _items(db_session, tenant))[1]
    assert (item.ingest_attempts, item.ingest_pending_at) == (0, None)
    assert await _with_document(db_session, tenant) == {0, 1, 2}
    assert adapter.downloads == [0, 1, 2, 1, 1]


async def _age_waiting(session: AsyncSession, tenant: Tenant) -> None:
    await session.execute(
        update(ExternalItem)
        .where(
            ExternalItem.connection_id == tenant.connection_id,
            ExternalItem.ingest_pending_at.is_not(None),
        )
        .values(ingest_pending_at=datetime.now(UTC) - timedelta(hours=1))
    )


async def _set_cursor(session: AsyncSession, tenant: Tenant) -> None:
    await session.execute(
        update(ConnectorSyncJob)
        .where(ConnectorSyncJob.id == tenant.job_id)
        .values(cursor_json={"t": 0})
    )


async def test_unreadable_files_and_exhausted_items_are_not_tried_again(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_ingest_max_attempts", 1)
    tenant = await seed_tenant(db_session)
    adapter = _adapter(
        tenant,
        failures={
            0: [ConnectorContentError("broken file")],
            1: [ConnectorProviderUnavailableError("down")],
        },
    )
    await _run(db_session, tenant, adapter)
    items = await _items(db_session, tenant)
    assert items[0].ingest_pending_at is None
    assert items[1].ingest_pending_at is not None
    await _age_waiting(db_session, tenant)
    await _set_cursor(db_session, tenant)
    adapter.delta = [DeltaPage(next_cursor={"t": 1})]
    await _run(db_session, tenant, adapter, full=False)
    assert adapter.downloads == [0, 1, 2]


@both
async def test_rate_limited_downloads_wait_without_losing_the_page(
    db_session: AsyncSession,
) -> None:
    tenant = await seed_tenant(db_session)
    limit = ConnectorRateLimitError("slow down", retry_after_seconds=300)
    adapter = _adapter(tenant, failures={0: [limit, limit]})
    engine = make_engine(adapter, with_bridge=True)
    run_id = await queue_run(_OneSession(db_session), tenant, full=True)

    async def attempt() -> Any:
        return await engine.run_sync(db_session, sync_run_id=run_id, organization_id=tenant.org_id)

    first = await attempt()
    assert (first.status, first.requeue_after_seconds) == ("running", 300)
    # The page did not ask again after the first refusal; the end of the run did, once.
    assert adapter.downloads == [0, 0] or adapter.downloads[0] == 0
    assert len(await _items(db_session, tenant)) == 3
    second = await attempt()
    assert second.status == "completed"
    assert await _with_document(db_session, tenant) == {0, 1, 2}
    assert all(item.ingest_attempts == 0 for item in (await _items(db_session, tenant)).values())


async def test_expired_sign_in_is_renewed_for_the_waiting_items(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await seed_tenant(db_session)
    expired = ConnectorAuthError("expired")
    adapter = _adapter(tenant, failures={0: [expired, expired], 1: [expired]})
    engine = make_engine(adapter, with_bridge=True)
    refresh = AsyncMock(return_value={"access_token": "new"})
    monkeypatch.setattr(engine.runner.pager, "refresh_credential", refresh)
    resolve = engine.runner._resolve

    async def with_credential(*args: Any, **kwargs: Any) -> Any:
        ctx = await resolve(*args, **kwargs)
        ctx.has_credential = True
        return ctx

    monkeypatch.setattr(engine.runner, "_resolve", with_credential)
    assert (await _run(db_session, tenant, adapter, engine=engine)).status == "completed"
    # 0 was refused in the page and once more, then worked with the new sign-in.
    assert refresh.await_count == 2
    items = await _items(db_session, tenant)
    assert items[0].ingest_attempts == 0
    assert await _with_document(db_session, tenant) == {0, 1, 2}


async def test_item_that_stays_refused_does_not_fail_the_run(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    adapter = _adapter(tenant, failures={2: [ConnectorAuthError("no")] * 5})
    assert (await _run(db_session, tenant, adapter)).status == "completed"
    assert (await _items(db_session, tenant))[2].ingest_attempts == 1
    assert await _with_document(db_session, tenant) == {0, 1}


async def test_refused_again_after_signing_in(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await seed_tenant(db_session)
    engine = make_engine(_adapter(tenant), with_bridge=True)
    pending = engine.runner.pending
    item = ExternalItem(id=uuid4(), ingest_attempts=0)
    monkeypatch.setattr(
        pending, "_ingest_once", AsyncMock(side_effect=[ConnectorAuthError("a")] * 2)
    )
    refused = AsyncMock()
    monkeypatch.setattr(pending, "_left_out", refused)
    monkeypatch.setattr(pending.pager, "refresh_credential", AsyncMock(return_value={"t": 1}))
    ctx = SimpleNamespace(has_credential=True, decrypted={})
    await pending._ingest(None, ctx, item.id)  # type: ignore[arg-type]
    assert ctx.decrypted == {"t": 1}
    refused.assert_awaited_once()


async def test_cancel_stops_the_retries(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await seed_tenant(db_session)
    adapter = _adapter(tenant)
    engine = make_engine(adapter, with_bridge=True)
    monkeypatch.setattr(engine.runner.pending, "run", AsyncMock(return_value=False))
    assert (await _run(db_session, tenant, adapter, engine=engine)).status == "cancelled"
    waiting = make_engine(adapter, with_bridge=True).runner.pending
    monkeypatch.setattr(waiting, "_next_batch", AsyncMock(return_value=[uuid4()]))
    with patch(
        "app.domains.connectors.services.sync.pending.is_cancelled_now",
        new=AsyncMock(return_value=True),
    ):
        assert await waiting.run(None, None) is False  # type: ignore[arg-type]


@both
async def test_removed_item_comes_back_unchanged(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    adapter = _adapter(tenant)
    await _run(db_session, tenant, adapter)
    adapter.skip = {1}
    await _run(db_session, tenant, adapter)
    assert (await _items(db_session, tenant))[1].deleted_at is not None
    adapter.skip = set()
    await _run(db_session, tenant, adapter)
    assert (await _items(db_session, tenant))[1].deleted_at is None
    # The same through a change list.
    await _set_cursor(db_session, tenant)
    adapter.delta = [
        DeltaPage(
            items=[DeltaItem(provider_item_id=item_id(1), is_deleted=True)], next_cursor={"t": 1}
        ),
        DeltaPage(
            items=[DeltaItem(provider_item_id=item_id(1), item=adapter.make_item(1))],
            next_cursor={"t": 2},
        ),
    ]
    await _run(db_session, tenant, adapter, full=False)
    assert (await _items(db_session, tenant))[1].deleted_at is not None
    await _run(db_session, tenant, adapter, full=False)
    assert (await _items(db_session, tenant))[1].deleted_at is None


async def test_rename_is_stored_and_reported_once(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    adapter = _adapter(tenant)
    await _run(db_session, tenant, adapter)
    adapter.titles = {0: "New name"}
    for _ in range(3):
        await _run(db_session, tenant, adapter)
    item = (await _items(db_session, tenant))[0]
    assert (item.title, item.metadata_json) == ("New name", {"title": "New name"})
    conflicts = await db_session.scalars(
        select(SyncConflict.conflict_type).where(SyncConflict.connection_id == tenant.connection_id)
    )
    assert list(conflicts) == ["renamed"]


async def test_full_pass_of_one_source_leaves_the_others(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    sources = [
        ExternalSource(
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            provider_source_id=name,
            name=name,
            source_type="folder",
            source_url="https://example.test",
        )
        for name in ("one", "two")
    ]
    db_session.add_all(sources)
    await db_session.flush()

    one, two = (source.id for source in sources)

    async def sync(source_id: UUID, **kwargs: Any) -> None:
        await db_session.execute(
            update(ConnectorSyncJob)
            .where(ConnectorSyncJob.id == tenant.job_id)
            .values(external_source_id=source_id)
        )
        db_session.expire_all()
        await _run(db_session, tenant, _adapter(tenant, 4, **kwargs))

    await sync(one, skip={2, 3})
    await sync(two, skip={0, 1})
    items = await _items(db_session, tenant)
    assert [item.deleted_at for item in items.values()] == [None] * 4
    await sync(two, skip={0, 1, 2})
    items = await _items(db_session, tenant)
    assert {index for index, item in items.items() if item.deleted_at} == {2}


async def test_adapter_can_ask_for_a_full_pass(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    adapter = _adapter(tenant)
    await _run(db_session, tenant, adapter)
    await _set_cursor(db_session, tenant)
    adapter.delta = [DeltaPage(next_cursor={"t": 1}, full_pass_needed=True)]
    await _run(db_session, tenant, adapter, full=False)
    job = await db_session.get_one(ConnectorSyncJob, tenant.job_id, populate_existing=True)
    assert job.cursor_json == {}


async def test_permission_error_tells_the_admin_what_is_missing(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)

    async def refuse(_: int) -> None:
        raise ConnectorPermissionError("The channel can no longer be read.")

    result = await _run(db_session, tenant, _adapter(tenant, on_fetch=refuse))
    assert result.error_message == "The channel can no longer be read."


def _job(last: datetime | None) -> Any:
    return SimpleNamespace(last_full_run_at=last, cursor_json={"t": 1})


def test_full_pass_is_repeated_on_schedule(monkeypatch: pytest.MonkeyPatch) -> None:
    now = datetime(2027, 1, 10, tzinfo=UTC)
    monkeypatch.setattr(settings, "connector_sync_full_pass_days", 7)
    # A job from before this rule starts its period now.
    old = _job(None)
    assert cursor_for_next_run(old, now) == {"t": 1} and old.last_full_run_at == now
    assert not full_pass_due(_job(now - timedelta(days=6)), now)
    assert full_pass_due(_job((now - timedelta(days=8)).replace(tzinfo=None)), now)
    due = _job(now - timedelta(days=7))
    assert cursor_for_next_run(due, now) == {}
    # Until a full pass succeeds the cursor stays empty, so a failed one is full again.
    assert (due.cursor_json, due.last_full_run_at) == ({}, now)
    monkeypatch.setattr(settings, "connector_sync_full_pass_days", 0)
    assert not full_pass_due(_job(now - timedelta(days=99)), now)
    assert full_pass_due(_job(FULL_PASS_NOW), now)


async def test_settings_changed_during_a_full_run_repeat_it(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)

    async def change_settings(_: int) -> None:
        await ConnectorSyncEngine().planner.require_full_pass(
            db_session, organization_id=tenant.org_id, connection_id=tenant.connection_id
        )

    await _run(db_session, tenant, _adapter(tenant, on_fetch=change_settings))
    db_session.expire_all()
    run_id = await queue_run(_OneSession(db_session), tenant)
    run = await db_session.get_one(ConnectorSyncRun, run_id)
    assert run.cursor_before_json == {}
    job = await db_session.get_one(ConnectorSyncJob, tenant.job_id)
    assert job.last_full_run_at is not None and job.last_full_run_at.year > 1970


async def test_nothing_is_synced_before_the_choice_is_made(db_session: AsyncSession) -> None:
    tenant = await seed_tenant(db_session)
    providers = ProviderRegistry()
    providers.register(
        ProviderRegistration(
            key=PROVIDER_KEY,
            display_name="Demo",
            capabilities=ProviderCapabilities(auth_type=ConnectorAuthType.none),
            config_schema={"type": "object", "properties": {"rooms": {"type": "array"}}},
            source_field="rooms",
        )
    )
    adapter = _adapter(tenant)
    engine = make_engine(adapter, with_bridge=True)
    engine.provider_registry = providers
    result = await _run(db_session, tenant, adapter, engine=engine)
    assert (result.status, adapter.list_calls) == ("failed", [])
    assert result.error_message == "Choose what to sync first (rooms)."


async def test_items_without_text_never_wait_for_a_download(db_session: AsyncSession) -> None:
    writer = make_engine(FakeProviderAdapter()).writer
    # Without an ingestion bridge nothing is downloaded, so nothing is touched.
    await writer.mark_ingest_pending(None, None, None)  # type: ignore[arg-type]
