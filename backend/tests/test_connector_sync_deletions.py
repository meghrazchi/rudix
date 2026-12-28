"""Mass deletions wait for a second full pass; everything else is removed as before."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select

from app.core.config import settings
from app.domains.connectors.services.sync import deletions, lease
from app.models.connector_sync import ConnectorSyncJob, ConnectorSyncRun
from tests.connector_sync_support import (
    SqliteDb,
    cancel,
    item_counts,
    load_job_row,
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


async def synced(db: SqliteDb, total: int = 60) -> Any:
    async with db.factory() as session, session.begin():
        tenant = await seed_tenant(session)
    await full_pass(db, tenant, total)
    return tenant


async def full_pass(
    db: SqliteDb, tenant: Any, total: int, *, run_id: UUID | None = None, skip: Any = ()
) -> ConnectorSyncRun:
    run_id = run_id or await queue_run(db.factory, tenant, full=True)
    engine = make_engine(scale_adapter(tenant, total, skip=set(skip)))
    result = await engine.run_sync(
        db.factory, sync_run_id=run_id, organization_id=tenant.org_id, lease_owner="t"
    )
    assert result.status == "completed"
    return await load_run_row(db.factory, run_id)


async def planned(db: SqliteDb) -> ConnectorSyncRun | None:
    async with db.factory() as session:
        return await session.scalar(
            select(ConnectorSyncRun).where(ConnectorSyncRun.waiting_reason == "confirm")
        )


async def test_the_second_pass_removes_what_is_missing_twice(db: SqliteDb) -> None:
    tenant = await synced(db)
    first = await full_pass(db, tenant, 0)
    assert (first.deletions_held, first.items_deleted) == (60, 0)
    second = await planned(db)
    assert second is not None and second.resume_at is not None
    assert (second.status, second.trigger_type) == ("queued", "confirm")

    async with db.factory() as session, session.begin():
        assert await lease.reap_stale_runs(session, now=datetime.now(UTC), limit=5) == []
        later = datetime.now(UTC) + timedelta(seconds=600)
        sent = await lease.reap_stale_runs(session, now=later, limit=5)
    assert [row[0] for row in sent] == [second.id]

    done = await full_pass(db, tenant, 0, run_id=second.id)
    assert (done.deletions_held, done.items_deleted) == (0, 60)
    assert await item_counts(db.factory, tenant) == (0, 60)
    assert (await load_job_row(db.factory, tenant.job_id)).deletions_held_run_id is None


async def test_a_source_that_is_back_loses_nothing(db: SqliteDb) -> None:
    tenant = await synced(db)
    await full_pass(db, tenant, 0)
    # "Sync now" brings the waiting second pass forward instead of being refused.
    run_id = await queue_run(db.factory, tenant)
    waiting = await planned(db)
    assert waiting is None
    done = await full_pass(db, tenant, 60, run_id=run_id)
    assert (done.trigger_type, done.items_deleted) == ("confirm", 0)
    assert await item_counts(db.factory, tenant) == (60, 0)


async def test_two_passes_that_disagree_remove_only_the_common_part(db: SqliteDb) -> None:
    tenant = await synced(db)
    first = await full_pass(db, tenant, 60, skip=range(0, 30))
    assert first.deletions_held == 30
    run_id = await queue_run(db.factory, tenant)
    second = await full_pass(db, tenant, 60, run_id=run_id, skip=range(25, 60))
    # Missing twice: 25 to 29. The other 30 of the second pass wait again, without a third run.
    assert (second.items_deleted, second.deletions_held) == (5, 30)
    assert await item_counts(db.factory, tenant) == (55, 5)
    assert await planned(db) is None
    job = await load_job_row(db.factory, tenant.job_id)
    assert job.deletions_held_run_id == second.id and job.cursor_json == {}


async def test_flapping_with_nothing_in_common_removes_nothing(db: SqliteDb) -> None:
    tenant = await synced(db)
    await full_pass(db, tenant, 60, skip=range(0, 30))
    run_id = await queue_run(db.factory, tenant)
    second = await full_pass(db, tenant, 60, run_id=run_id, skip=range(30, 60))
    assert (second.items_deleted, second.deletions_held) == (0, 30)


async def test_the_check_can_be_turned_off_and_small_changes_pass(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    tenant = await synced(db)
    assert (await full_pass(db, tenant, 35)).items_deleted == 25
    monkeypatch.setattr(settings, "connector_sync_delete_guard_percent", 0)
    assert (await full_pass(db, tenant, 0)).items_deleted == 35


async def test_the_decision_survives_a_new_task(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the first batch fewer items are missing; the answer must not change with that."""
    tenant = await synced(db)
    monkeypatch.setattr(settings, "connector_sync_delete_guard_percent", 0)
    monkeypatch.setattr(settings, "connector_sync_tombstone_batch_size", 20)
    monkeypatch.setattr(settings, "connector_sync_run_budget_seconds", 0)
    engine = make_engine(scale_adapter(tenant, 0))
    run_id = await queue_run(db.factory, tenant, full=True)
    statuses = []
    for number in range(9):
        result = await engine.run_sync(
            db.factory, sync_run_id=run_id, organization_id=tenant.org_id, lease_owner=f"t{number}"
        )
        statuses.append(result.status)
        monkeypatch.setattr(settings, "connector_sync_delete_guard_percent", 50)
        if result.status == "completed":
            break
    assert statuses[-1] == "completed" and len(statuses) > 3
    assert await item_counts(db.factory, tenant) == (0, 60)


@pytest.mark.parametrize("answers", [[True], [False, True]])
async def test_a_cancel_before_or_between_batches_stops(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch, answers: list[bool]
) -> None:
    tenant = await synced(db)
    run_id = await queue_run(db.factory, tenant, full=True)
    engine = make_engine(scale_adapter(tenant, 59))

    async def cancelled(*_: Any) -> bool:
        answer = answers.pop(0)
        if answer:
            await cancel(db.factory, tenant, run_id)
        return answer

    monkeypatch.setattr(deletions, "is_cancelled_now", cancelled)
    result = await engine.run_sync(db.factory, sync_run_id=run_id, organization_id=tenant.org_id)
    assert result.status == "cancelled"
    assert await item_counts(db.factory, tenant) == (60, 0)


async def test_an_earlier_pass_that_is_unknown_here_confirms_nothing(db: SqliteDb) -> None:
    tenant = await synced(db)
    async with db.factory() as session, session.begin():
        job = await session.get_one(ConnectorSyncJob, tenant.job_id)
        job.deletions_held_run_id = uuid4()
    run = await full_pass(db, tenant, 0)
    assert (run.deletions_held, run.items_deleted) == (60, 0)


async def test_a_run_without_its_job_row_is_decided_alone(db: SqliteDb) -> None:
    tenant = await synced(db)
    async with db.factory() as session, session.begin():
        run = await session.scalar(select(ConnectorSyncRun))
        assert run is not None
        assert await session.get(ConnectorSyncJob, tenant.job_id) is not None
        guard = deletions.SyncDeletions(make_engine(AsyncMock()), AsyncMock())
        assert await guard._review(session, run, None) == (
            {"remove": True, "also_unseen_by": None},
            0,
        )
