"""What happens to bad items, downloads, groups, lost messages and tasks that are cut off."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
import pytest_asyncio
from billiard.exceptions import SoftTimeLimitExceeded
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError, OperationalError

from app.core.config import settings
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.oauth_lifecycle import OAuthRefreshUnavailableError
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    ItemPage,
)
from app.domains.connectors.services.sync import lease, pages
from app.domains.connectors.services.sync.context import (
    LoopState,
    RunContext,
)
from app.domains.connectors.services.sync.fetcher import SyncFetcher
from app.models.connector import ConnectorConnection, ExternalItem
from app.models.connector_sync import ConnectorSyncRun
from app.workers import connector_sync_tasks as tasks
from tests.connector_sync_support import (
    SqliteDb,
    WorkerKilled,
    item_counts,
    load_run_row,
    make_engine,
    queue_run,
    scale_adapter,
    seed_tenant,
    sqlite_factory,
)


@pytest_asyncio.fixture
async def db(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[SqliteDb]:
    async for value in sqlite_factory(sqlite_template_db, tmp_path):
        yield value


@pytest_asyncio.fixture
async def tenant(db: SqliteDb) -> Any:
    async with db.factory() as session, session.begin():
        return await seed_tenant(session)


async def run_once(db: SqliteDb, engine: Any, tenant: Any, run_id: Any, owner: str = "t") -> Any:
    async with asyncio.timeout(20):
        return await engine.run_sync(
            db.factory, sync_run_id=run_id, organization_id=tenant.org_id, lease_owner=owner
        )


async def update_run(db: SqliteDb, run_id: Any, **values: Any) -> None:
    async with db.factory() as session, session.begin():
        run = await session.get_one(ConnectorSyncRun, run_id)
        for name, value in values.items():
            setattr(run, name, value)


def context(**values: Any) -> RunContext:
    base: dict[str, Any] = {
        "run_id": uuid4(),
        "organization_id": uuid4(),
        "connection_id": uuid4(),
        "sync_job_id": uuid4(),
        "owner": "t",
        "adapter": None,
        "decrypted": {},
        "provider_key": "demo",
        "provider_source_id": None,
        "external_source_id": None,
        "incremental": False,
        "has_credential": False,
        "state": LoopState(cursor={}),
    }
    return RunContext(**{**base, **values})


# -- items and downloads -----------------------------------------------------------------


async def test_too_many_bad_items_stop_the_run(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_max_skipped_items", 2)
    adapter = scale_adapter(tenant, 10)
    make = adapter.make_item
    adapter.make_item = lambda index: make(index).model_copy(update={"title": object()})  # type: ignore[method-assign]
    run_id = await queue_run(db.factory, tenant)
    result = await run_once(db, make_engine(adapter), tenant, run_id)
    assert result.error_message == "10 items could not be read. Nothing was removed."


@pytest.mark.parametrize("position", ["slice", "item"])
async def test_an_outage_of_the_database_is_no_bad_item(position: str) -> None:
    outage = OperationalError("x", {}, Exception())
    failures = [outage] if position == "slice" else [ValueError(), outage]
    engine = SimpleNamespace(
        differ=SimpleNamespace(apply_full_chunk=AsyncMock(side_effect=failures))
    )
    session = MagicMock()
    session.begin_nested.return_value.__aexit__.return_value = False
    pager = pages.SyncPager(engine)  # type: ignore[arg-type]
    with pytest.raises(OperationalError):
        await pager._store_chunk(session, context(), MagicMock(), [object()], {})


async def test_a_bad_changed_item_is_left_out_and_an_outage_is_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = SimpleNamespace(_upsert_item_if_changed=AsyncMock(side_effect=ValueError("x")))
    pager = pages.SyncPager(engine)  # type: ignore[arg-type]
    skip = AsyncMock()
    monkeypatch.setattr(pager, "_skip_item", skip)
    monkeypatch.setattr(pager, "_tenant_item", lambda _ctx, item: item)
    session = MagicMock()
    session.begin_nested.return_value.__aexit__.return_value = False
    delta = SimpleNamespace(is_deleted=False, permission_revoked=False, item=MagicMock())
    args = (session, context(), MagicMock(), MagicMock(), [delta], [])
    await pager._apply_delta_chunk(*args)  # type: ignore[arg-type]
    skip.assert_awaited_once()
    engine._upsert_item_if_changed.side_effect = OSError("away")
    with pytest.raises(OSError):
        await pager._apply_delta_chunk(*args)  # type: ignore[arg-type]


async def test_a_source_that_stops_during_downloads_is_tried_later(
    db: SqliteDb, tenant: Any
) -> None:
    down = True

    async def download(_item: str) -> None:
        if down:
            raise ConnectorProviderUnavailableError("down")

    adapter = scale_adapter(tenant, 20, file_every=1, on_download=download)
    engine = make_engine(adapter, with_bridge=True)
    run_id = await queue_run(db.factory, tenant)
    result = await run_once(db, engine, tenant, run_id)
    assert result.status == "running" and result.requeue_after_seconds == 60
    # Nothing is lost: every item is stored, and its file waits.
    assert await item_counts(db.factory, tenant) == (20, 0)
    down = False
    await update_run(db, run_id, error_details_json={})
    assert (await run_once(db, engine, tenant, run_id, "t2")).status == "completed"


async def test_a_page_leaves_slow_downloads_to_the_end(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_page_download_seconds", -1)
    monkeypatch.setattr(settings, "connector_sync_run_budget_seconds", 0)
    adapter = scale_adapter(tenant, 3, file_every=1)
    engine = make_engine(adapter, with_bridge=True)
    run_id = await queue_run(db.factory, tenant)
    results = []
    while not results or results[-1].status == "running":
        assert len(results) < 12
        results.append(await run_once(db, engine, tenant, run_id, f"t{len(results)}"))
    assert results[-1].status == "completed" and len(results) > 3
    async with db.factory() as session:
        items = (await session.scalars(ExternalItem.__table__.select())).all()
    assert len(items) == 3


async def test_an_unexpected_error_of_one_waiting_file_is_counted(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_page_download_seconds", -1)
    engine = make_engine(scale_adapter(tenant, 2, file_every=1), with_bridge=True)
    once = AsyncMock(side_effect=ValueError("x"))
    monkeypatch.setattr(engine.runner.pending, "_ingest_once", once)
    run_id = await queue_run(db.factory, tenant)
    assert (await run_once(db, engine, tenant, run_id)).status == "completed"
    assert (await load_run_row(db.factory, run_id)).items_skipped == 2
    # They failed yesterday: also when the page leaves them behind again, this run tries them.
    async with db.factory() as session, session.begin():
        yesterday = datetime.now(UTC) - timedelta(days=1)
        await session.execute(update(ExternalItem).values(ingest_pending_at=yesterday))
    once.side_effect = OSError("away")
    run_id = await queue_run(db.factory, tenant, full=True)
    assert (await run_once(db, engine, tenant, run_id)).status == "running"


@pytest.mark.parametrize("where", ["download", "bridge"])
async def test_the_time_limit_is_no_failed_download(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    adapter = scale_adapter(tenant, 1, file_every=1)
    engine = make_engine(adapter, with_bridge=True)
    limit = AsyncMock(side_effect=SoftTimeLimitExceeded)
    if where == "download":
        adapter.on_download = limit
    else:
        monkeypatch.setattr(engine.ingestion_bridge, "ingest_item", limit)
    run_id = await queue_run(db.factory, tenant)
    with pytest.raises(SoftTimeLimitExceeded):
        await run_once(db, engine, tenant, run_id)
    assert await item_counts(db.factory, tenant) == (0, 0)


@pytest.mark.parametrize("where", ["download", "bridge"])
async def test_a_failed_file_needs_no_listener(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch, where: str
) -> None:
    adapter = scale_adapter(tenant, 1, file_every=1)
    engine = make_engine(adapter, with_bridge=True)
    run_id = await queue_run(db.factory, tenant)
    assert (await run_once(db, engine, tenant, run_id)).status == "completed"
    failure = AsyncMock(side_effect=ValueError("x"))
    if where == "download":
        adapter.on_download = failure
    else:
        monkeypatch.setattr(engine.ingestion_bridge, "ingest_item", failure)
    async with db.factory() as session, session.begin():
        run = await session.get_one(ConnectorSyncRun, run_id)
        connection = await session.get_one(ConnectorConnection, tenant.connection_id)
        await session.refresh(connection, ["provider"])
        outcome = await engine._maybe_ingest_file_item(
            session,
            run=run,
            connection=connection,
            adapter=adapter,
            norm_item=adapter.make_item(0),
            decrypted_credential={},
        )
    assert outcome is None
    failure.assert_awaited_once()


async def test_a_file_the_bridge_refuses_keeps_the_page(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = make_engine(scale_adapter(tenant, 3, file_every=2), with_bridge=True)
    monkeypatch.setattr(
        engine.ingestion_bridge,
        "ingest_item",
        AsyncMock(side_effect=IntegrityError("x", {}, Exception())),
    )
    run_id = await queue_run(db.factory, tenant)
    result = await run_once(db, engine, tenant, run_id)
    assert (result.status, result.items_seen) == ("completed", 3)
    assert await item_counts(db.factory, tenant) == (3, 0)
    assert (await load_run_row(db.factory, run_id)).items_skipped >= 2


async def test_a_worker_that_dies_after_the_deletions_reaches_the_limit(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = make_engine(scale_adapter(tenant, 3), with_bridge=True)
    monkeypatch.setattr(engine.runner.pending, "run", AsyncMock(side_effect=WorkerKilled))
    run_id = await queue_run(db.factory, tenant)
    for number in range(settings.connector_sync_max_resumes + 1):
        with pytest.raises(WorkerKilled):
            await run_once(db, engine, tenant, run_id, f"t{number}")
        await update_run(db, run_id, heartbeat_at=datetime.now(UTC) - timedelta(days=1))
    assert (await run_once(db, engine, tenant, run_id, "last")).status == "failed"
    assert (await load_run_row(db.factory, run_id)).error_details_json["code"] == "worker_lost"


async def test_a_sign_in_service_that_is_down_is_temporary() -> None:
    lifecycle = SimpleNamespace(
        refresh_oauth_credential=AsyncMock(side_effect=OAuthRefreshUnavailableError("down"))
    )
    engine = SimpleNamespace(_oauth_lifecycle=lifecycle)
    connection = SimpleNamespace(id=uuid4())
    credential = SimpleNamespace(auth_type="oauth2")
    with pytest.raises(ConnectorProviderUnavailableError):
        await SyncFetcher(engine).refreshed_credential(  # type: ignore[arg-type]
            MagicMock(),
            connection=connection,  # type: ignore[arg-type]
            credential=credential,  # type: ignore[arg-type]
            organization_id=uuid4(),
            used_access_token="old",
        )


# -- groups ------------------------------------------------------------------------------


async def test_groups_continue_after_the_last_saved_batch(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_run_budget_seconds", 0)
    engine = make_engine(scale_adapter(tenant, 1))
    ids = [f"g{number:02d}" for number in range(45)]
    saved: set[str] = set()

    async def waiting(*_: Any, **__: Any) -> list[str]:
        return [group_id for group_id in ids if group_id not in saved]

    async def save(*_: Any, group_id: str, **__: Any) -> None:
        saved.add(group_id)

    monkeypatch.setattr(engine.access.repository, "group_ids", waiting)
    monkeypatch.setattr(engine.access.repository, "save_group_members", save)
    asked: list[str] = []

    async def members(*, group_ids: list[str], **_: Any) -> list[GroupMembers]:
        asked.extend(group_ids)
        return [GroupMembers(group_id=group_id, members=[]) for group_id in (*group_ids, "other")]

    engine.adapter_registry.require("scale_provider").fetch_group_members = members  # type: ignore[method-assign]
    run_id = await queue_run(db.factory, tenant)
    for number in range(12):
        if (await run_once(db, engine, tenant, run_id, f"t{number}")).status == "completed":
            break
    assert asked == ids
    assert (await load_run_row(db.factory, run_id)).status == "completed"


# -- lease and sweep ---------------------------------------------------------------------


async def sweep(db: SqliteDb, now: datetime) -> list[Any]:
    async with db.factory() as session, session.begin():
        return [row[0] for row in await lease.reap_stale_runs(session, now=now, limit=9)]


async def test_a_queued_run_is_sent_again_after_doubling_waits(db: SqliteDb, tenant: Any) -> None:
    run_id = await queue_run(db.factory, tenant)
    now = datetime.now(UTC)
    gaps = []
    for _ in range(6):
        gap = 0
        while not await sweep(db, now + timedelta(minutes=gap)):
            gap += 5
        gaps.append(gap)
        now += timedelta(minutes=gap)
    assert gaps == [15, 35, 65, 125, 245, 245]
    assert (await load_run_row(db.factory, run_id)).status == "queued"


async def test_a_run_that_waits_for_a_cap_is_left_alone(db: SqliteDb, tenant: Any) -> None:
    run_id = await queue_run(db.factory, tenant)
    now = datetime.now(UTC)
    async with db.factory() as session, session.begin():
        await lease.hold_for_cap(session, run_id=run_id, until=now + timedelta(hours=2))
    assert await sweep(db, now + timedelta(hours=2)) == []


async def test_a_wait_whose_message_was_lost_is_sent_again(db: SqliteDb, tenant: Any) -> None:
    run_id = await queue_run(db.factory, tenant)
    now = datetime.now(UTC)
    until = now + timedelta(minutes=30)
    await update_run(
        db, run_id, status="running", heartbeat_at=until, resume_at=until, waiting_reason="error"
    )
    assert await sweep(db, until + timedelta(seconds=60)) == []
    assert await sweep(db, until + timedelta(seconds=180)) == [run_id]


async def test_a_second_message_never_runs_twice(db: SqliteDb, tenant: Any) -> None:
    seconds: list[Any] = []

    async def twice(_offset: int) -> None:
        seconds.append(await run_once(db, other, tenant, run_id, "second"))

    other = make_engine(scale_adapter(tenant, 5))
    engine = make_engine(scale_adapter(tenant, 5, on_fetch=twice))
    run_id = await queue_run(db.factory, tenant)
    assert (await run_once(db, engine, tenant, run_id, "first")).status == "completed"
    assert seconds[0].error_message == "run is leased by another worker"
    assert (await run_once(db, other, tenant, run_id, "third")).error_message == (
        "run already finished"
    )


async def test_runs_without_progress_are_counted(db: SqliteDb, tenant: Any) -> None:
    run_id = await queue_run(db.factory, tenant)
    now = datetime.now(UTC) + timedelta(hours=1)

    async def counts() -> dict[str, int]:
        async with db.factory() as session:
            return await lease.count_stalled_runs(session, now=now)

    assert await counts() == {"waiting": 0, "queued": 1, "running": 0}
    await update_run(db, run_id, status="running", resume_at=now + timedelta(hours=1))
    assert await counts() == {"waiting": 1, "queued": 0, "running": 0}
    await update_run(db, run_id, last_progress_at=now)
    assert await counts() == {"waiting": 0, "queued": 0, "running": 0}


# -- the task ----------------------------------------------------------------------------


class Raises:
    """Stands in for ``run_async``: raises the given errors in turn, then runs nothing."""

    def __init__(self, *errors: BaseException | None) -> None:
        self.errors = list(errors)

    def __call__(self, coro: Any) -> dict[str, Any]:
        coro.close()
        error = self.errors.pop(0)
        if error is not None:
            raise error
        return {}


IDS = {"sync_run_id": str(uuid4()), "organization_id": str(uuid4())}


def test_the_time_limit_sends_the_run_again(monkeypatch: pytest.MonkeyPatch) -> None:
    sent = MagicMock()
    monkeypatch.setattr(tasks.run_connector_sync, "apply_async", sent)
    monkeypatch.setattr(tasks, "run_async", Raises(SoftTimeLimitExceeded(), None))
    assert tasks.run_connector_sync.run(**IDS)["requeue_after_seconds"] == 1
    assert sent.call_args.kwargs["countdown"] == 1
    sent.reset_mock()
    monkeypatch.setattr(tasks, "run_async", Raises(SoftTimeLimitExceeded(), OSError()))
    assert tasks.run_connector_sync.run(**IDS)["status"] == "interrupted"
    sent.assert_not_called()


def test_an_outage_ends_with_the_sweep_and_a_defect_does_not(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = tasks.run_connector_sync
    monkeypatch.setattr(task, "max_retries", 0)
    monkeypatch.setattr(tasks, "run_async", Raises(OSError("db"), ValueError("defect")))
    assert task.run(**IDS)["status"] == "interrupted"
    with pytest.raises(ValueError):
        task.run(**IDS)


async def test_give_back_keeps_the_checkpoint_and_counts(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "SessionLocal", db.factory)
    run_id = await queue_run(db.factory, tenant)
    await update_run(db, run_id, status="running", lease_owner="t", checkpoint_cursor={"offset": 5})
    await tasks._give_back_async(
        sync_run_id=str(run_id), organization_id=str(tenant.org_id), lease_owner="t"
    )
    run = await load_run_row(db.factory, run_id)
    assert (run.lease_owner, run.resume_count) == (None, 1)
    assert run.checkpoint_cursor == {"offset": 5}


async def test_a_terminal_failure_leaves_the_run_of_another_worker(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tasks, "SessionLocal", db.factory)
    run_id = await queue_run(db.factory, tenant)
    await update_run(db, run_id, status="running", lease_owner="other")
    await tasks._mark_run_failed_async(
        sync_run_id=str(run_id),
        organization_id=str(tenant.org_id),
        error_message="x",
        lease_owner="mine",
    )
    assert (await load_run_row(db.factory, run_id)).status == "running"


async def test_a_content_error_names_no_type(db: SqliteDb, tenant: Any) -> None:
    pager = pages.SyncPager(MagicMock())
    pager._record_content_skip = AsyncMock()  # type: ignore[method-assign]
    ctx = context()
    await pager._skip_item(MagicMock(), ctx, MagicMock(), object(), ConnectorContentError("x"))
    assert pager._record_content_skip.await_args.kwargs == {"reason": "content_error"}
    assert ctx.state.items_skipped == 1


async def test_empty_pages_are_fine_while_the_cursor_moves(db: SqliteDb, tenant: Any) -> None:
    adapter = scale_adapter(tenant, 30)
    adapter.page_size_override = 10
    adapter.skip = set(range(10, 20))
    run_id = await queue_run(db.factory, tenant)
    result = await run_once(db, make_engine(adapter), tenant, run_id)
    assert (result.status, result.items_seen, result.pages_committed) == ("completed", 20, 3)
    assert ItemPage(items=[], has_more=False).next_cursor is None
