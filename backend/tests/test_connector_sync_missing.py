"""A provider whose listing may leave things out is asked before a missing item is removed."""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import pytest_asyncio
from sqlalchemy import update
from structlog.testing import capture_logs

from app.core.config import settings
from app.domains.connectors.providers.notion import adapter as notion
from app.domains.connectors.providers.notion.http import NotionNotFoundError
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    MissingItem,
)
from app.models.connector import ExternalItem
from tests.connector_sync_support import (
    PAGE,
    ScaleAdapter,
    SqliteDb,
    cancel,
    item_counts,
    item_id,
    load_run_row,
    make_engine,
    queue_run,
    seed_tenant,
    sqlite_factory,
)

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def db(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[SqliteDb]:
    async for value in sqlite_factory(sqlite_template_db, tmp_path):
        yield value


@dataclass
class SearchAdapter(ScaleAdapter):
    listing_may_omit = True  # type: ignore[misc]
    gone: set[int] = field(default_factory=set)
    asked: list[str] = field(default_factory=list)
    on_ask: Callable[[], Awaitable[None]] | None = None

    async def find_gone(self, *, items: Any, **kwargs: Any) -> set[str]:
        if self.on_ask is not None:
            await self.on_ask()
        self.asked += [item.provider_item_id for item in items]
        return {item_id(index) for index in self.gone}


async def start(db: SqliteDb, total: int = 60) -> tuple[Any, SearchAdapter]:
    async with db.factory() as session, session.begin():
        tenant = await seed_tenant(session)
    adapter = SearchAdapter(
        total=total,
        organization_id=tenant.org_id,
        connection_id=tenant.connection_id,
        page_size_override=PAGE,
    )
    await run(db, tenant, adapter)
    async with db.factory() as session, session.begin():
        await session.execute(
            update(ExternalItem).values(updated_at=datetime(2026, 1, 1, tzinfo=UTC))
        )
    return tenant, adapter


async def run(db: SqliteDb, tenant: Any, adapter: SearchAdapter, run_id: UUID | None = None) -> Any:
    run_id = run_id or await queue_run(db.factory, tenant, full=True)
    result = await make_engine(adapter).run_sync(
        db.factory, sync_run_id=run_id, organization_id=tenant.org_id, lease_owner="t"
    )
    return result


async def test_only_confirmed_items_are_removed(db: SqliteDb) -> None:
    tenant, adapter = await start(db)
    # 40 is confirmed too but was listed: the listing counts.
    adapter.skip, adapter.gone = set(range(25)), {3, 7, 40}
    result = await run(db, tenant, adapter)
    assert (result.status, result.items_deleted) == ("completed", 2)
    assert sorted(adapter.asked) == sorted(item_id(index) for index in range(25))
    assert await item_counts(db.factory, tenant) == (58, 2)


async def test_items_asked_about_last_time_wait_behind_the_others(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Items the search never returns must not use up every run's checks."""
    monkeypatch.setattr(settings, "connector_sync_missing_checks_per_run", 15)
    tenant, adapter = await start(db)
    adapter.skip = set(range(25))
    await run(db, tenant, adapter)
    first = set(adapter.asked)
    assert len(adapter.asked) == 15
    adapter.asked = []
    await run(db, tenant, adapter)
    assert len(adapter.asked) == 15
    assert first | set(adapter.asked) == {item_id(index) for index in range(25)}
    assert await item_counts(db.factory, tenant) == (60, 0)


async def test_a_new_task_goes_on_counting(db: SqliteDb, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "connector_sync_missing_checks_per_run", 22)
    tenant, adapter = await start(db)
    adapter.skip = set(range(25))
    monkeypatch.setattr(settings, "connector_sync_run_budget_seconds", 0)
    run_id = await queue_run(db.factory, tenant, full=True)
    tasks = 0
    while (await run(db, tenant, adapter, run_id)).status != "completed":
        tasks += 1
        assert tasks < 12
    assert tasks > 1
    assert len(adapter.asked) == 22
    assert (await load_run_row(db.factory, run_id)).items_deleted == 0


async def test_what_is_gone_leaves_in_one_run(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deleted table with many rows must not stay searchable over several full passes."""
    monkeypatch.setattr(settings, "connector_sync_missing_checks_per_run", 1)
    tenant, adapter = await start(db)
    adapter.skip = adapter.gone = set(range(25))
    result = await run(db, tenant, adapter)
    assert (result.status, result.items_deleted) == ("completed", 25)
    assert await item_counts(db.factory, tenant) == (35, 25)


async def test_nothing_is_left_when_the_last_check_answers(
    db: SqliteDb, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_missing_checks_per_run", 5)
    tenant, adapter = await start(db)
    adapter.skip = set(range(5))
    with capture_logs() as logs:
        result = await run(db, tenant, adapter)
    assert (result.status, result.items_deleted, len(adapter.asked)) == ("completed", 0, 5)
    assert "connector.sync.missing_items_left" not in {entry["event"] for entry in logs}


async def test_cancelled_between_two_questions(db: SqliteDb) -> None:
    tenant, adapter = await start(db)
    adapter.skip = adapter.gone = set(range(25))
    run_id = await queue_run(db.factory, tenant, full=True)

    async def stop() -> None:
        await cancel(db.factory, tenant, run_id)

    adapter.on_ask = stop
    result = await run(db, tenant, adapter, run_id)
    assert result.status == "cancelled"
    assert len(adapter.asked) == 20


async def test_an_adapter_without_an_answer_says_gone() -> None:
    found = await ScaleAdapter().find_gone(
        items=[MissingItem("a", "folder")], provider_source_id=None, decrypted_credential={}
    )
    assert found == {"a"}


# -- Notion -----------------------------------------------------------------------------------


def comment(name: str, page: str | None = "p1") -> MissingItem:
    return MissingItem(f"comment:{name}", "comment", page)


async def ask_notion(
    answers: dict[str, Any], items: list[MissingItem], **settings_: Any
) -> set[str]:
    adapter = notion.NotionConnectorAdapter()

    async def get(*, access_token: str, path: str, params: Any = None) -> dict[str, Any]:
        answer = answers[path]
        if isinstance(answer, Exception):
            raise answer
        return dict(answer)

    adapter._get_json = get  # type: ignore[method-assign]
    return await adapter.find_gone(
        items=items,
        provider_source_id=None,
        decrypted_credential={"access_token": "placeholder", **settings_},
    )


async def test_notion_with_a_choice_has_a_complete_list() -> None:
    items = [MissingItem("p1", "cloud_file")]
    assert await ask_notion({}, items, page_ids=["p2"]) == {"p1"}
    assert await ask_notion({}, items, database_ids=["d1"]) == {"p1"}


async def test_notion_comments_belong_to_their_page() -> None:
    listed = {"results": [{"id": "c1"}], "has_more": False}
    asked = [comment("c1"), comment("c2")]
    there = {"/pages/p1": {"id": "p1"}, "/comments": listed}
    assert await ask_notion(there, asked, include_comments=True) == {"comment:c2"}
    everything = {"comment:c1", "comment:c2"}
    assert await ask_notion({}, asked) == everything, "comments were switched off"
    trashed = {"/pages/p1": {"id": "p1", "in_trash": True}}
    assert await ask_notion(trashed, asked, include_comments=True) == everything
    lost = {"/pages/p1": NotionNotFoundError("gone")}
    assert await ask_notion(lost, asked, include_comments=True) == everything
    refused = {**there, "/comments": ConnectorPermissionError("no capability")}
    assert await ask_notion(refused, asked, include_comments=True) == everything
    assert await ask_notion({}, [comment("c3", None)], include_comments=True) == {"comment:c3"}
