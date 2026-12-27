"""The Box adapter under the real sync engine: stored cursors and the full-pass request."""

from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from app.domains.connectors.providers.box.adapter import BoxConnectorAdapter
from app.models.connector import ExternalItem
from tests.connector_sync_support import (
    SqliteDb,
    load_job_row,
    make_engine,
    queue_run,
    seed_tenant,
    sqlite_factory,
)
from tests.test_connector_box_support import FakeBox, credential, standard_box


@pytest_asyncio.fixture
async def db(sqlite_template_db: Path, tmp_path: Path) -> AsyncIterator[SqliteDb]:
    async for value in sqlite_factory(sqlite_template_db, tmp_path):
        yield value


@pytest.fixture(autouse=True)
def _no_broker() -> Any:
    with patch("app.application.outbox._publish", return_value=None):
        yield


class SignedIn(BoxConnectorAdapter):
    """The test tenant has no credential, so the adapter adds one."""

    async def list_items(self, **kwargs: Any) -> Any:
        return await super().list_items(**{**kwargs, "decrypted_credential": credential()})

    async def delta_sync(self, **kwargs: Any) -> Any:
        return await super().delta_sync(**{**kwargs, "decrypted_credential": credential()})


async def test_full_delta_and_requested_full_pass(db: SqliteDb) -> None:
    box: FakeBox = standard_box()
    adapter = SignedIn(transport=httpx.MockTransport(box.handle))
    async with db.factory() as session, session.begin():
        tenant = await seed_tenant(session)
    engine = make_engine(adapter)

    async def run() -> Any:
        run_id = await queue_run(db.factory, tenant)
        result = await engine.run_sync(
            db.factory, sync_run_id=run_id, organization_id=tenant.org_id, lease_owner="t"
        )
        assert result.status == "completed", result.error_message
        return (await load_job_row(db.factory, tenant.job_id)).cursor_json

    async def live() -> set[str]:
        async with db.factory() as session:
            rows = await session.execute(
                select(ExternalItem.provider_item_id).where(ExternalItem.deleted_at.is_(None))
            )
            return set(rows.scalars().all())

    assert (await run())["phase"] == "full"
    assert await live() == {"folder:10", "folder:11", "file:1", "file:3"}

    trashed = box.files.pop("1")
    box.event("ITEM_TRASH", "file", "1")
    assert (await run())["phase"] == "delta"
    assert await live() == {"folder:10", "folder:11", "file:3"}

    # Restored with the same content: it comes back.
    box.files["1"] = trashed
    box.event("ITEM_UNDELETE_VIA_TRASH", "file", "1")
    await run()
    assert "file:1" in await live()
    box.files.pop("1")
    box.event("ITEM_TRASH", "file", "1")
    await run()

    # A folder leaves: the delta asks for a full pass, and the next run is one.
    box.folders["11"]["parent_id"] = "20"
    box.event("ITEM_MOVE", "folder", "11")
    assert await run() == {}
    assert (await run())["phase"] == "full"
    assert await live() == {"folder:10"}
