"""Microsoft Teams connector run by the real sync engine: cursors, documents, removals."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, patch

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.models.connector_access import ExternalPrincipal
from app.models.document import Document
from tests.connector_sync_support import (
    SqliteDb,
    count,
    item_counts,
    make_engine,
    queue_run,
    seed_tenant,
    sqlite_factory,
)
from tests.test_connector_microsoft_teams import (
    GENERAL,
    NOW,
    TEAM,
    FakeGraph,
    answer_once,
    credential,
    iso,
)


@pytest_asyncio.fixture
async def db(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[SqliteDb]:
    async for value in sqlite_factory(sqlite_template_db, tmp_path):
        yield value


@pytest.fixture(autouse=True)
def _no_broker() -> Any:
    with (
        patch("app.application.outbox._publish", return_value=None),
        patch(
            "app.domains.connectors.services.ingestion_bridge._upload_to_storage", new=AsyncMock()
        ),
    ):
        yield


def _with_credential(graph: FakeGraph, engine: ConnectorSyncEngine) -> ConnectorSyncEngine:
    """The seeded test connection has no sign-in; hand its adapter the placeholder."""
    adapter = graph.adapter
    for name in ("list_items", "delta_sync", "download_file_content", "fetch_group_members"):
        original = getattr(adapter, name)

        def call(original: Any = original, **kwargs: Any) -> Any:
            return original(**{**kwargs, "decrypted_credential": credential([GENERAL])})

        setattr(adapter, name, call)
    return engine


async def test_engine_runs_full_then_delta(db: SqliteDb) -> None:
    graph = FakeGraph()
    engine = _with_credential(graph, make_engine(graph.adapter, with_bridge=True))
    async with db.factory() as session, session.begin():
        tenant = await seed_tenant(session)

    async def run() -> Any:
        run_id = await queue_run(db.factory, tenant)
        result = await engine.run_sync(
            db.factory, sync_run_id=run_id, organization_id=tenant.org_id
        )
        assert result.status == "completed", result.error_message
        return result

    for number in range(1, 6):
        graph.post(number, f"post {number}", NOW - timedelta(days=number))
    assert (await run()).items_upserted == 5
    assert await count(db.factory, Document) == 5
    # Every text came from the listing: no thread was fetched a second time.
    assert not any("/messages/" in call and "delta" not in call for call in graph.calls)

    graph.now = NOW + timedelta(hours=1)
    assert (await run()).items_upserted == 0

    graph.now = NOW + timedelta(hours=2)
    graph.reply(5, 50, "answer")
    graph.touch(graph.posts[GENERAL]["1"], 1, deletedDateTime=iso(graph.now))
    result = await run()
    assert (result.items_upserted, result.items_deleted) == (1, 1)
    assert await item_counts(db.factory, tenant) == (4, 1)
    assert await count(db.factory, Document) == 5

    graph.now = NOW + timedelta(hours=3)
    graph.reply(4, 40, "during the outage")
    graph.overrides.append(
        answer_once(lambda url: "/delta" in url, lambda: httpx.Response(410, json={}))
    )
    result = await run()
    assert (result.items_upserted, result.items_deleted) == (1, 0)
    assert await item_counts(db.factory, tenant) == (4, 1)
    # The next run is a full pass and finds a thread that vanished without a trace.
    del graph.posts[GENERAL]["3"]
    graph.now = NOW + timedelta(hours=4)
    result = await run()
    assert (result.items_upserted, result.items_deleted) == (0, 1)
    assert await item_counts(db.factory, tenant) == (3, 2)


async def test_team_members_are_stored_for_the_threads(db: SqliteDb) -> None:
    graph = FakeGraph()
    engine = _with_credential(graph, make_engine(graph.adapter))
    async with db.factory() as session, session.begin():
        tenant = await seed_tenant(session)
    graph.post(1, "one")

    def directory(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/organization"):
            row = {"id": "tenant", "verifiedDomains": [{"name": "contoso.test"}]}
        elif request.url.path.endswith("/members"):
            row = {"userId": "ann", "email": "ann@contoso.test", "roles": [], "tenantId": "tenant"}
        else:
            return None
        return httpx.Response(200, json={"value": [row]})

    graph.overrides.append(directory)
    run_id = await queue_run(db.factory, tenant)
    result = await engine.run_sync(db.factory, sync_run_id=run_id, organization_id=tenant.org_id)
    assert result.status == "completed", result.error_message
    async with db.factory() as session:
        principals = (await session.scalars(select(ExternalPrincipal))).all()
    assert {(p.kind, p.provider_id, p.email) for p in principals} == {
        ("group", TEAM, None),
        ("user", "ann", "ann@contoso.test"),
    }
