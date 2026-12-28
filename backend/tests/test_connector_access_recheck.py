"""Readers of stored items are asked for again between two full passes, a few in each run."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from celery.exceptions import SoftTimeLimitExceeded
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.connectors.repositories.item_access import ItemAccessRepository
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.deadline import CallTimeoutError
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderAdapter,
    ConnectorRateLimitError,
    DeltaItem,
    DeltaPage,
)
from app.domains.connectors.services.sync import recheck as recheck_module
from app.domains.connectors.services.sync.access import SyncAccessWriter
from app.domains.connectors.services.sync.context import BudgetSpentError, RunContext
from app.domains.connectors.services.sync.lease import LeaseLostError
from app.models.connector import ExternalItem
from app.models.connector_access import ExternalItemAccess
from app.models.connector_sync import ConnectorSyncRun
from tests.connector_sync_support import Tenant, item_id, make_engine, queue_run, seed_tenant
from tests.test_source_access_c0a import (
    ANN,
    BOB,
    TEAM,
    AccessAdapter,
    _member,
    _offline,
    _OneSession,
    _set_policy,
    _sync,
    _visible,
)

pytest_plugins = ["tests.cov_http3_support"]
both = pytest.mark.both_dialects
__all__ = ["_offline"]

ANN_ONLY = ItemAccess.restricted([ANN])
LONG_AGO = datetime(2026, 1, 1, tzinfo=UTC)
BOB_ONLY = ItemAccess.restricted([BOB])


@dataclass
class CheckedAdapter(AccessAdapter):
    """``access`` is what the source says now; a change of it is not reported as a change."""

    rechecks_access: bool = True
    silent: set[int] = field(default_factory=set)
    errors: list[Exception | None] = field(default_factory=list)
    # Any call with one of these fails.
    broken: set[int] = field(default_factory=set)
    # Runs once, while the source answers.
    meanwhile: Callable[[], Awaitable[None]] | None = None
    asked: list[list[int]] = field(default_factory=list)

    async def delta_sync(self, **kwargs: Any) -> DeltaPage:
        return DeltaPage(items=[], next_cursor={"since": "2"})

    async def fetch_item_access(
        self, *, provider_item_ids: Sequence[str], decrypted_credential: dict[str, Any]
    ) -> dict[str, ItemAccess]:
        numbers = [int(provider_item_id[5:]) for provider_item_id in provider_item_ids]
        self.asked.append(numbers)
        if self.errors and (error := self.errors.pop(0)):
            raise error
        if self.broken & set(numbers):
            raise CallTimeoutError("no answer")
        now = dict(self.access)
        if self.meanwhile:
            happens, self.meanwhile = self.meanwhile, None
            await happens()
        return {item_id(n): now[n] for n in numbers if n not in self.silent}


async def _stored(session: AsyncSession, total: int, **kwargs: Any) -> tuple[Tenant, Any]:
    """A connection after its first full pass; item 0 was checked longest ago."""
    tenant = await seed_tenant(session)
    await _set_policy(session, tenant, "enforced")
    adapter = CheckedAdapter(
        total=total,
        organization_id=tenant.org_id,
        connection_id=tenant.connection_id,
        page_size_override=50,
        file_every=1,
        access=dict.fromkeys(range(total), ANN_ONLY),
        **kwargs,
    )
    await _sync(session, tenant, adapter)
    assert adapter.asked == [], "a full pass has just read every item"
    rows = await session.execute(
        select(ExternalItem.id, ExternalItem.provider_item_id).filter_by(
            connection_id=tenant.connection_id
        )
    )
    for row_id, provider_item_id in rows.all():
        age = timedelta(hours=100 - int(provider_item_id[5:]))
        await ItemAccessRepository().mark_checked(
            session, item_ids=[row_id], now=datetime.now(UTC) - age
        )
    return tenant, adapter


async def _queue(session: AsyncSession, tenant: Tenant) -> Any:
    run_id = await queue_run(_OneSession(session), tenant)
    await session.execute(
        update(ConnectorSyncRun)
        .where(ConnectorSyncRun.id == run_id)
        .values(cursor_before_json={"since": "1"})
    )
    return run_id


async def _run(session: AsyncSession, tenant: Tenant, adapter: Any, run_id: Any = None) -> str:
    result = await make_engine(adapter, with_bridge=True).run_sync(
        session,
        sync_run_id=run_id or await _queue(session, tenant),
        organization_id=tenant.org_id,
    )
    return str(result.status)


@both
async def test_a_lost_right_ends_without_a_change_of_the_item(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two in each run: after three runs each of the five had its turn, longest unchecked first."""
    monkeypatch.setattr(settings, "connector_access_checks_per_run", 2)
    tenant, adapter = await _stored(db_session, 5)
    ann = await _member(db_session, tenant, "ann@example.test")
    bob = await _member(db_session, tenant, "bob@example.test")
    adapter.access = dict.fromkeys(range(5), BOB_ONLY)
    for ann_sees in ({2, 3, 4}, {4}, set()):
        assert await _run(db_session, tenant, adapter) == "completed"
        assert await _visible(db_session, tenant, ann) == ann_sees
        assert await _visible(db_session, tenant, bob) == {0, 1, 2, 3, 4} - ann_sees
    # The last run has room for one that had its turn first.
    assert adapter.asked[:2] == [[0, 1], [2, 3]]
    assert adapter.asked[2] in ([4, 0], [4, 1])


async def test_a_new_group_gets_its_members_in_the_same_run(db_session: AsyncSession) -> None:
    tenant, adapter = await _stored(db_session, 1)
    adapter.access, adapter.groups = {0: ItemAccess.restricted([TEAM])}, {"g-team": [BOB]}
    await _run(db_session, tenant, adapter)
    bob = await _member(db_session, tenant, "bob@example.test")
    assert await _visible(db_session, tenant, bob) == {0}


async def test_an_unclear_answer_closes_and_a_missing_one_waits(db_session: AsyncSession) -> None:
    tenant, adapter = await _stored(db_session, 3, silent={1})
    adapter.access = {0: ItemAccess.unknown(), 1: BOB_ONLY, 2: ANN_ONLY}
    await _run(db_session, tenant, adapter)
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, ann) == {1, 2}
    # The one without an answer does not hold up the others.
    assert adapter.asked == [[0, 1, 2]]


async def test_a_part_that_only_has_silent_items_changes_nothing(db_session: AsyncSession) -> None:
    tenant, adapter = await _stored(db_session, 1, silent={0})
    adapter.access = {0: BOB_ONLY}
    assert await _run(db_session, tenant, adapter) == "completed"
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, ann) == {0}


async def test_an_error_ends_the_checks_and_not_the_run(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recheck_module, "_ITEMS_PER_CALL", 1)
    tenant, adapter = await _stored(db_session, 3)
    adapter.access = dict.fromkeys(range(3), BOB_ONLY)
    # A short limit is waited for; a long one ends the checks of this run.
    short = ConnectorRateLimitError("wait", retry_after_seconds=1)
    long = ConnectorRateLimitError("wait", retry_after_seconds=3600)
    adapter.errors = [short, None, long]
    assert await _run(db_session, tenant, adapter) == "completed"
    assert adapter.asked == [[0], [0], [1]]
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, ann) == {1, 2}
    # The items that were not checked are the first ones of the next run.
    adapter.asked = []
    await _run(db_session, tenant, adapter)
    assert adapter.asked == [[1], [2], [0]]


async def test_one_file_that_breaks_the_call_does_not_keep_the_others(
    db_session: AsyncSession,
) -> None:
    tenant, adapter = await _stored(db_session, 12)
    adapter.access, adapter.broken = dict.fromkeys(range(12), BOB_ONLY), {5}
    ann = await _member(db_session, tenant, "ann@example.test")
    for _ in range(3):
        assert await _run(db_session, tenant, adapter) == "completed"
    assert await _visible(db_session, tenant, ann) == {5}, "it keeps its readers, nobody new"


async def test_an_outage_is_noticed_after_two_calls(db_session: AsyncSession) -> None:
    tenant, adapter = await _stored(db_session, 12)
    adapter.broken = set(range(12))
    assert await _run(db_session, tenant, adapter) == "completed"
    assert adapter.asked == [list(range(12)), [0]]


@pytest.mark.parametrize("error", [LeaseLostError("x"), SoftTimeLimitExceeded()])
async def test_the_end_of_the_worker_is_not_an_error_of_the_source(
    db_session: AsyncSession, error: Exception
) -> None:
    tenant, adapter = await _stored(db_session, 1)
    adapter.errors = [error]
    groups = adapter.group_calls.copy()
    try:
        assert await _run(db_session, tenant, adapter) == "lease_lost"
    except SoftTimeLimitExceeded:
        assert isinstance(error, SoftTimeLimitExceeded)
    assert adapter.asked == [[0]] and adapter.group_calls == groups


async def _written_elsewhere(session: AsyncSession, tenant: Tenant, access: ItemAccess) -> None:
    """Another sync job of the connection stores the readers of item 0."""
    run: Any = SimpleNamespace(organization_id=tenant.org_id, connection_id=tenant.connection_id)
    item = SimpleNamespace(provider_item_id=item_id(0), access=access)
    await SyncAccessWriter(make_engine(None)).record_page(session, run, [item], {})


async def test_an_older_answer_gives_nothing_back(db_session: AsyncSession) -> None:
    """Two sync jobs of one connection: the other one stored fewer readers in between."""
    tenant, adapter = await _stored(db_session, 1)
    both_read = ItemAccess.restricted([ANN, BOB])
    adapter.access = {0: both_read}
    adapter.meanwhile = lambda: _written_elsewhere(db_session, tenant, BOB_ONLY)
    ann = await _member(db_session, tenant, "ann@example.test")
    bob = await _member(db_session, tenant, "bob@example.test")
    await _written_elsewhere(db_session, tenant, both_read)
    await db_session.execute(update(ExternalItemAccess).values(updated_at=LONG_AGO))
    await _run(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == set()
    assert await _visible(db_session, tenant, bob) == {0}


async def test_an_older_page_gives_nothing_back(db_session: AsyncSession) -> None:
    """The same the other way round: a check ends the right while a page is on its way."""
    tenant, adapter = await _stored(db_session, 1)
    ann = await _member(db_session, tenant, "ann@example.test")
    item = adapter.make_item(0)

    async def page(**kwargs: Any) -> DeltaPage:
        await _written_elsewhere(db_session, tenant, BOB_ONLY)
        return DeltaPage(items=[DeltaItem(provider_item_id=item_id(0), item=item)])

    adapter.delta_sync, adapter.silent = page, {0}
    await _run(db_session, tenant, adapter)
    assert await _visible(db_session, tenant, ann) == set()


async def test_a_failed_full_pass_checks_and_goes_on_where_it_was(
    db_session: AsyncSession,
) -> None:
    """The checks after a failure must not make the listing look complete."""
    tenant, adapter = await _stored(db_session, 3)
    adapter.access = {0: BOB_ONLY, 1: ItemAccess.restricted([TEAM]), 2: BOB_ONLY}
    adapter.groups = {"g-team": [BOB]}

    async def broken(**kwargs: Any) -> Any:
        raise ConnectorContentError("a strange answer")

    adapter.list_items = broken
    run_id = await queue_run(_OneSession(db_session), tenant, full=True)
    assert await _run(db_session, tenant, adapter, run_id) == "failed"
    ann = await _member(db_session, tenant, "ann@example.test")
    assert await _visible(db_session, tenant, ann) == set() and adapter.asked == [[0, 1, 2]]
    assert adapter.group_calls[-1] == ["g-team"]
    run = await db_session.get_one(ConnectorSyncRun, run_id, populate_existing=True)
    assert run.checkpoint_cursor is None


@pytest.mark.parametrize(
    ("error", "status"), [(BudgetSpentError(), "failed"), (LeaseLostError("x"), "lease_lost")]
)
async def test_checks_that_break_off_after_a_failure(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, error: Exception, status: str
) -> None:
    tenant, adapter = await _stored(db_session, 1)
    monkeypatch.setattr(
        adapter, "delta_sync", AsyncMock(side_effect=ConnectorContentError("strange"))
    )
    monkeypatch.setattr(recheck_module.AccessRecheck, "_check", AsyncMock(side_effect=error))
    assert await _run(db_session, tenant, adapter) == status


async def test_a_run_that_goes_on_keeps_to_its_limit(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(recheck_module, "_ITEMS_PER_CALL", 1)
    monkeypatch.setattr(settings, "connector_access_checks_per_run", 2)
    tenant, adapter = await _stored(db_session, 4)
    check, stopped = RunContext.check_budget, False

    def spent(self: RunContext) -> None:
        nonlocal stopped
        if adapter.asked and not stopped:
            stopped = True
            raise BudgetSpentError
        check(self)

    monkeypatch.setattr(RunContext, "check_budget", spent)
    run_id = await _queue(db_session, tenant)
    assert await _run(db_session, tenant, adapter, run_id) == "running"
    assert await _run(db_session, tenant, adapter, run_id) == "completed"
    assert adapter.asked == [[0], [1]]


@pytest.mark.parametrize("off", ["setting", "adapter"])
async def test_it_can_be_off(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, off: str
) -> None:
    tenant, adapter = await _stored(db_session, 1)
    if off == "setting":
        monkeypatch.setattr(settings, "connector_access_checks_per_run", 0)
    else:
        adapter.rechecks_access = False
    assert await _run(db_session, tenant, adapter) == "completed"
    assert adapter.asked == []


async def test_only_live_items_with_text_of_this_connection(db_session: AsyncSession) -> None:
    tenant, _ = await _stored(db_session, 3)
    await _stored(db_session, 3)  # another organization with the same ids
    ours = ExternalItem.connection_id == tenant.connection_id
    for number, values in ((0, {"deleted_at": datetime.now(UTC)}), (1, {"item_type": "folder"})):
        await db_session.execute(
            update(ExternalItem)
            .where(ours, ExternalItem.provider_item_id == item_id(number))
            .values(**values)
        )
    ask = {"connection_id": tenant.connection_id, "checked_before": datetime.now(UTC), "limit": 9}
    repository = ItemAccessRepository()
    found = await repository.longest_unchecked(db_session, organization_id=tenant.org_id, **ask)
    assert found == [item_id(2)]
    assert not await repository.longest_unchecked(db_session, organization_id=uuid4(), **ask)


async def test_other_adapters_are_not_asked() -> None:
    assert ConnectorProviderAdapter.rechecks_access is False
    answer = await ConnectorProviderAdapter.fetch_item_access(
        AsyncMock(spec=ConnectorProviderAdapter), provider_item_ids=["a"], decrypted_credential={}
    )
    assert answer == {}
