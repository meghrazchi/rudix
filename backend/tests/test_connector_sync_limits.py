"""The parts that keep a sync from stalling: deadlines, pulse, paging watch, releases, lease."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from billiard.exceptions import SoftTimeLimitExceeded
from sqlalchemy.exc import DBAPIError, IntegrityError, OperationalError

from app.core.config import settings
from app.domains.connectors.services.deadline import CallTimeoutError, with_deadline
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from app.domains.connectors.services.sync import lease, pulse
from app.domains.connectors.services.sync.context import (
    BudgetSpentError,
    LoopState,
    RunContext,
    task_budget_seconds,
)
from app.domains.connectors.services.sync.errors import (
    NoProgressError,
    SyncStoppedError,
    describe,
    is_temporary,
)
from app.domains.connectors.services.sync.paging import PagingWatch
from app.models.connector_sync import ConnectorSyncRun
from app.workers.base_task import PermanentTaskError, TransientTaskError
from tests.connector_sync_support import (
    SqliteDb,
    WorkerKilled,
    cancel,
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


# -- errors ------------------------------------------------------------------------------


def http_error(status: int) -> httpx.HTTPStatusError:
    request = httpx.Request("GET", "https://host.test/?token=hidden")
    return httpx.HTTPStatusError("bad", request=request, response=httpx.Response(status))


def database_error(sqlstate: str | None, *, lost: bool = False) -> DBAPIError:
    cause = SimpleNamespace(sqlstate=sqlstate)
    return DBAPIError("SELECT hidden", {}, cause, connection_invalidated=lost)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("error", "temporary", "code", "text"),
    [
        (SyncStoppedError("paging_loop", "Same page."), False, "paging_loop", "Same page."),
        (ConnectorAuthError(""), False, "auth_error", "The source refused the sign-in."),
        (ConnectorPermissionError("No."), False, "permission_denied", "No."),
        (NoProgressError("Nothing."), True, "no_progress", "Nothing."),
        (CallTimeoutError("Slow."), True, "source_timeout", "Slow."),
        (TransientTaskError(""), True, "source_unavailable", "The source is not available."),
        (PermanentTaskError("Broken."), False, "sync_error", "Broken."),
        (http_error(503), True, "source_unavailable", "The source is not available (HTTP 503)."),
        (http_error(429), True, "source_unavailable", "The source is not available (HTTP 429)."),
        (http_error(400), False, "sync_error", "The source refused the request (HTTP 400)."),
        (httpx.ReadTimeout("x"), True, "source_unavailable", "The source could not be reached."),
        (OSError("x"), True, "source_unavailable", "The source could not be reached."),
        (
            json.JSONDecodeError("x", "<html>", 0),
            True,
            "source_unavailable",
            "The source could not be reached.",
        ),
        (
            OperationalError("SELECT hidden", {}, Exception()),
            True,
            "database_unavailable",
            "The database could not be reached.",
        ),
        (
            database_error("40P01"),
            True,
            "database_unavailable",
            "The database could not be reached.",
        ),
        (
            database_error(None, lost=True),
            True,
            "database_unavailable",
            "The database could not be reached.",
        ),
        (database_error("22001"), False, "sync_error", "Unexpected error (DBAPIError)."),
        (
            IntegrityError("INSERT hidden", {}, Exception()),
            False,
            "sync_error",
            "Unexpected error (IntegrityError).",
        ),
        (KeyError("hidden"), False, "sync_error", "Unexpected error (KeyError)."),
    ],
)
def test_the_type_of_an_error_decides(
    error: Exception, temporary: bool, code: str, text: str
) -> None:
    assert is_temporary(error) is temporary
    assert describe(error) == (code, text)


def test_a_time_limit_is_no_problem_of_the_item() -> None:
    assert is_temporary(SoftTimeLimitExceeded())
    assert not is_temporary(WorkerKilled())


# -- deadline ----------------------------------------------------------------------------


async def test_deadline_returns_raises_and_times_out() -> None:
    async def value() -> int:
        return 7

    async def broken() -> int:
        raise ValueError("x")

    async def stubborn() -> int:
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            return 1
        return 0

    async def cancelled() -> int:
        raise asyncio.CancelledError

    assert await with_deadline(value(), 1) == 7
    with pytest.raises(ValueError):
        await with_deadline(broken(), 1)
    with pytest.raises(CallTimeoutError):
        await with_deadline(stubborn(), 0.01)
    with pytest.raises(ConnectorProviderUnavailableError):
        await with_deadline(cancelled(), 1)


async def test_deadline_passes_a_cancel_on() -> None:
    ended = asyncio.Event()

    async def call() -> None:
        try:
            await asyncio.sleep(60)
        finally:
            ended.set()

    outer = asyncio.create_task(with_deadline(call(), 60))
    await asyncio.sleep(0.01)
    outer.cancel()
    with pytest.raises(asyncio.CancelledError):
        await outer
    assert ended.is_set()


# -- paging watch and context ------------------------------------------------------------


def test_watch_counts_idle_pages_and_forgets_old_cursors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "connector_sync_max_idle_pages", 60)
    watch = PagingWatch.load(None)
    for number in range(60):
        watch = watch.after_page(
            fetched={"p": number}, following={"p": number + 1}, brought_news=False
        )
    stored = watch.dump()
    assert stored["idle_pages"] == 60 and len(stored["cursors"]) == 50
    # Kept with the checkpoint: a resumed run goes on counting.
    with pytest.raises(SyncStoppedError, match="without a new item"):
        PagingWatch.load(stored).after_page(
            fetched={"p": 60}, following={"p": 61}, brought_news=False
        )
    assert watch.after_page(fetched={"p": 60}, following={}, brought_news=True).idle_pages == 0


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


def test_budget_needs_one_step_and_fits_the_time_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = context()
    ctx.check_budget()
    ctx.budget_seconds = 0
    ctx.check_budget()
    ctx.advance()
    with pytest.raises(BudgetSpentError):
        ctx.check_budget()
    ctx.budget_seconds = 60
    ctx.check_budget()
    assert task_budget_seconds() == settings.connector_sync_run_budget_seconds
    monkeypatch.setattr(settings, "celery_task_time_limits", {})
    monkeypatch.setattr(settings, "celery_task_default_soft_time_limit", 100)
    assert task_budget_seconds() == 60


# -- pulse -------------------------------------------------------------------------------


@pytest.fixture
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pulse, "BEAT_SECONDS", 0.02)


async def test_a_stuck_run_is_stopped_and_tried_again(
    db: SqliteDb, tenant: Any, fast: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_stall_seconds", 0.1)

    async def stuck(_offset: int) -> None:
        await asyncio.sleep(60)

    run_id = await queue_run(db.factory, tenant)
    result = await run_once(
        db, make_engine(scale_adapter(tenant, 5, on_fetch=stuck)), tenant, run_id
    )
    assert result.status == "running" and result.requeue_after_seconds == 60
    run = await load_run_row(db.factory, run_id)
    assert (run.waiting_reason, run.error_details_json) == ("error", {"code": "no_progress"})


async def test_a_lost_lease_stops_the_call(db: SqliteDb, tenant: Any, fast: None) -> None:
    async def stolen(_offset: int) -> None:
        await update_run(db, run_id, lease_owner="other")
        await asyncio.sleep(60)

    run_id = await queue_run(db.factory, tenant)
    engine = make_engine(scale_adapter(tenant, 5, on_fetch=stolen))
    assert (await run_once(db, engine, tenant, run_id)).status == "lease_lost"


async def test_a_missed_heartbeat_is_only_logged(
    db: SqliteDb, tenant: Any, fast: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    real, calls = lease.owned_update, []

    async def flaky(session: Any, **kwargs: Any) -> None:
        if set(kwargs["values"]) == {"heartbeat_at"}:
            calls.append(1)
            raise OSError("away")
        await real(session, **kwargs)

    monkeypatch.setattr(lease, "owned_update", flaky)

    async def slow(_offset: int) -> None:
        await asyncio.sleep(0.2)

    run_id = await queue_run(db.factory, tenant)
    engine = make_engine(scale_adapter(tenant, 5, on_fetch=slow))
    assert (await run_once(db, engine, tenant, run_id)).status == "completed"
    assert len(calls) > 1


async def test_a_finished_pulse_stops_nobody() -> None:
    beat = pulse.Pulse(SimpleNamespace(shared=True), context())  # type: ignore[arg-type]
    async with beat:
        pass
    beat._stop(NoProgressError("late"))
    assert beat._reason is None


# -- releases ----------------------------------------------------------------------------


async def test_temporary_errors_wait_longer_each_time_and_end(db: SqliteDb, tenant: Any) -> None:
    async def down(_offset: int) -> None:
        raise ConnectorProviderUnavailableError("The source is down.")

    engine = make_engine(scale_adapter(tenant, 5, on_fetch=down))
    run_id = await queue_run(db.factory, tenant)
    waits = []
    for number in range(20):
        result = await run_once(db, engine, tenant, run_id, f"t{number}")
        if result.status == "failed":
            break
        waits.append(result.requeue_after_seconds)
    assert waits == [60, 120, 240, 480, 960, 1800]
    run = await load_run_row(db.factory, run_id)
    assert run.error_message == "The source is down. Tried 7 times."
    assert run.error_details_json["code"] == "source_unavailable"


async def test_a_permanent_error_fails_at_once_without_its_text(db: SqliteDb, tenant: Any) -> None:
    async def broken(_offset: int) -> None:
        raise ValueError("https://host.test/?token=hidden")

    engine = make_engine(scale_adapter(tenant, 5, on_fetch=broken))
    result = await run_once(db, engine, tenant, await queue_run(db.factory, tenant))
    assert (result.status, result.error_message) == ("failed", "Unexpected error (ValueError).")


@pytest.mark.parametrize("budget", [False, True])
async def test_a_cancel_wins_over_waiting(
    db: SqliteDb, tenant: Any, monkeypatch: pytest.MonkeyPatch, budget: bool
) -> None:
    async def cancelled(_offset: int) -> None:
        await cancel(db.factory, tenant, run_id)
        raise BudgetSpentError if budget else ConnectorProviderUnavailableError("down")

    engine = make_engine(scale_adapter(tenant, 5, on_fetch=cancelled))
    run_id = await queue_run(db.factory, tenant)
    assert (await run_once(db, engine, tenant, run_id)).status == "cancelled"


async def test_the_time_limit_leaves_the_run_to_the_task(db: SqliteDb, tenant: Any) -> None:
    async def limit(_offset: int) -> None:
        raise SoftTimeLimitExceeded

    engine = make_engine(scale_adapter(tenant, 5, on_fetch=limit))
    run_id = await queue_run(db.factory, tenant)
    with pytest.raises(SoftTimeLimitExceeded):
        await run_once(db, engine, tenant, run_id)
    assert (await load_run_row(db.factory, run_id)).status == "running"
