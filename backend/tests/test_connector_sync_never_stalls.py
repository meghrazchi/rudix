"""A sync ends, waits visibly, or fails with a reason: it never stalls and never deletes
because a listing was cut short. One test per way a run could hang or lose data."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch
from uuid import UUID

import httpx
import pytest
import pytest_asyncio

from app.core.config import settings
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    ItemPage,
)
from app.domains.connectors.services.sync import lease
from app.models.connector_sync import ConnectorSyncRun
from app.workers import connector_sync_tasks
from tests.connector_sync_support import (
    ScaleAdapter,
    SqliteDb,
    item_counts,
    load_run_row,
    make_engine,
    queue_run,
    scale_adapter,
    seed_tenant,
    sqlite_factory,
)

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[SqliteDb]:
    async for value in sqlite_factory(sqlite_template_db, tmp_path):
        yield value


async def tenant_of(db: SqliteDb) -> Any:
    async with db.factory() as session, session.begin():
        return await seed_tenant(session)


async def set_run(db: SqliteDb, run_id: UUID, **values: Any) -> None:
    async with db.factory() as session, session.begin():
        run = await session.get(ConnectorSyncRun, run_id)
        assert run is not None
        for key, value in values.items():
            setattr(run, key, value)


async def sync(db: SqliteDb, engine: Any, tenant: Any, run_id: UUID, owner: str = "t") -> Any:
    async with asyncio.timeout(20):
        return await engine.run_sync(
            db.factory, sync_run_id=run_id, organization_id=tenant.org_id, lease_owner=owner
        )


async def reap(db: SqliteDb, *, now: datetime | None = None) -> list[Any]:
    async with db.factory() as session, session.begin():
        return await lease.reap_stale_runs(session, now=now or datetime.now(UTC), limit=50)


async def failed_code(db: SqliteDb, run_id: UUID) -> str | None:
    run = await load_run_row(db.factory, run_id)
    assert run.status == "failed"
    return run.error_details_json["code"]


def answers(adapter: ScaleAdapter, answer: Any) -> ScaleAdapter:
    async def list_items(**kwargs: Any) -> ItemPage:
        adapter.list_calls.append(dict(kwargs["cursor"]))
        return answer(adapter, dict(kwargs["cursor"]))

    adapter.list_items = list_items  # type: ignore[method-assign]
    return adapter


# -- 1, 2: endless and cut listings ------------------------------------------------------


async def test_a_repeated_cursor_ends_the_run(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    adapter = answers(
        scale_adapter(tenant, 10),
        lambda a, _c: ItemPage(items=[a.make_item(1)], next_cursor={"page": "same"}, has_more=True),
    )
    run_id = await queue_run(db.factory, tenant)
    assert (await sync(db, make_engine(adapter), tenant, run_id)).status == "failed"
    assert await failed_code(db, run_id) == "paging_loop"


async def test_a_page_without_the_next_cursor_never_deletes(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    seeded = scale_adapter(tenant, 30)
    await sync(db, make_engine(seeded), tenant, await queue_run(db.factory, tenant))
    adapter = answers(
        scale_adapter(tenant, 30),
        lambda a, _c: ItemPage(items=[a.make_item(1)], next_cursor=None, has_more=True),
    )
    run_id = await queue_run(db.factory, tenant, full=True)
    assert (await sync(db, make_engine(adapter), tenant, run_id)).status == "failed"
    assert await failed_code(db, run_id) == "listing_incomplete"
    assert await item_counts(db.factory, tenant) == (30, 0)


async def test_a_suddenly_empty_source_is_confirmed_by_a_second_pass(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    await sync(
        db, make_engine(scale_adapter(tenant, 60)), tenant, await queue_run(db.factory, tenant)
    )
    run_id = await queue_run(db.factory, tenant, full=True)
    empty = make_engine(scale_adapter(tenant, 0))
    assert (await sync(db, empty, tenant, run_id)).status == "completed"
    assert await item_counts(db.factory, tenant) == (60, 0)


# -- 3, 4: slow calls and lost workers ---------------------------------------------------


async def test_the_heartbeat_moves_during_a_provider_call(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.domains.connectors.services.sync.pulse.BEAT_SECONDS", 0.05)
    tenant = await tenant_of(db)
    beats: list[Any] = []

    async def slow(_offset: int) -> None:
        for _ in range(2):
            beats.append((await load_run_row(db.factory, run_id)).heartbeat_at)
            await asyncio.sleep(0.4)

    run_id = await queue_run(db.factory, tenant)
    await sync(db, make_engine(scale_adapter(tenant, 5, on_fetch=slow)), tenant, run_id)
    assert beats[1] > beats[0]


async def test_a_run_whose_worker_keeps_dying_is_stopped(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    engine = make_engine(scale_adapter(tenant, 5))
    run_id = await queue_run(db.factory, tenant)
    old = datetime.now(UTC) - timedelta(days=1)
    for _ in range(30):
        await set_run(db, run_id, status="running", lease_owner="dead", heartbeat_at=old)
        await reap(db)
    assert (await sync(db, engine, tenant, run_id)).status == "failed"
    assert await failed_code(db, run_id) == "worker_lost"


async def test_a_queued_run_whose_message_was_lost_is_sent_again(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    run_id = await queue_run(db.factory, tenant)
    assert await reap(db) == []
    assert [r[0] for r in await reap(db, now=datetime.now(UTC) + timedelta(hours=2))] == [run_id]


# -- 6, 7: temporary errors and rate limits ----------------------------------------------


@pytest.mark.parametrize(
    "error",
    [
        ConnectorProviderUnavailableError("503"),
        httpx.ConnectError("refused"),
        TimeoutError(),
    ],
)
async def test_a_temporary_error_keeps_the_checkpoint_and_continues(
    db: SqliteDb, error: Exception
) -> None:
    tenant = await tenant_of(db)
    adapter = scale_adapter(tenant, 30)
    adapter.page_size_override = 10
    down = True

    async def fail(offset: int) -> None:
        if offset == 10 and down:
            raise error

    adapter.on_fetch = fail
    engine = make_engine(adapter)
    run_id = await queue_run(db.factory, tenant)
    result = await sync(db, engine, tenant, run_id)
    assert result.status == "running" and result.requeue_after_seconds
    down = False
    result = await sync(db, engine, tenant, run_id, "t2")
    assert (result.status, result.items_seen) == ("completed", 30)


async def test_rate_limits_without_progress_end(db: SqliteDb) -> None:
    tenant = await tenant_of(db)

    async def limited(_offset: int) -> None:
        raise ConnectorRateLimitError("429", retry_after_seconds=10**7)

    engine = make_engine(scale_adapter(tenant, 5, on_fetch=limited))
    run_id = await queue_run(db.factory, tenant)
    waits = []
    for attempt in range(60):
        result = await sync(db, engine, tenant, run_id, f"t{attempt}")
        if result.status == "failed":
            break
        waits.append(result.requeue_after_seconds)
    assert await failed_code(db, run_id) == "rate_limited_too_long"
    assert max(waits) <= 3600


# -- 9, 10: bad items and terminal failures ----------------------------------------------


async def test_one_bad_item_does_not_stop_the_run(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    adapter = scale_adapter(tenant, 30)
    make = adapter.make_item

    def broken(index: int) -> Any:
        item = make(index)
        return item.model_copy(update={"title": object()}) if index == 7 else item

    adapter.make_item = broken  # type: ignore[method-assign]
    run_id = await queue_run(db.factory, tenant)
    result = await sync(db, make_engine(adapter), tenant, run_id)
    assert (result.status, result.items_seen) == ("completed", 30)
    assert await item_counts(db.factory, tenant) == (29, 0)
    assert (await load_run_row(db.factory, run_id)).items_skipped == 1


async def test_a_terminal_failure_also_ends_a_queued_run(db: SqliteDb) -> None:
    tenant = await tenant_of(db)
    run_id = await queue_run(db.factory, tenant)
    with patch.object(connector_sync_tasks, "SessionLocal", db.factory):
        await connector_sync_tasks._mark_run_failed_async(
            sync_run_id=str(run_id), organization_id=str(tenant.org_id), error_message="x"
        )
    assert await failed_code(db, run_id) == "task_terminal_failure"


# -- 8: the time limit -------------------------------------------------------------------


async def test_a_long_first_sync_continues_in_a_new_task(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_run_budget_seconds", 0)
    tenant = await tenant_of(db)
    adapter = scale_adapter(tenant, 30)
    adapter.page_size_override = 10
    engine = make_engine(adapter)
    engine.sleep = AsyncMock()
    run_id = await queue_run(db.factory, tenant)
    tasks = 0
    result = None
    while result is None or result.status == "running":
        tasks += 1
        assert tasks < 20
        result = await sync(db, engine, tenant, run_id, f"t{tasks}")
    assert (result.status, result.items_seen) == ("completed", 30)
    assert tasks >= 3 and len(adapter.list_calls) == 3
