"""Notion's search is no inventory: what it leaves out is read by id before it is removed."""

from __future__ import annotations

from collections.abc import Callable
from typing import cast

import pytest

from app.core.config import settings
from tests.connector_simulation.providers.notion import Notion, _error
from tests.connector_simulation.wire import Fault
from tests.connector_simulation.world import Tenant, World

pytestmark = pytest.mark.timeout(60)


async def _synced(world: World) -> tuple[Notion, Tenant]:
    service = Notion("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    return service, tenant


def _forget(service: Notion, page: str) -> None:
    """The page and its comments are not expected any more."""
    del service.expected[page]
    for comment in service.comments.pop(page, []):
        del service.expected[f"comment:{comment['id']}"]


def _unshare(service: Notion) -> None:
    del service.entries[service.first]


def _trash(service: Notion) -> None:
    service.entries[service.first].update(archived=True, in_trash=True)


async def test_what_the_search_leaves_out_stays(world: World) -> None:
    service, tenant = await _synced(world)
    database = next(i for i, entry in service.entries.items() if entry["object"] == "database")
    service.left_out = {service.first, database}
    result = await world.sync_ok(tenant, full=True)
    assert result.items_deleted == 0
    await world.check(tenant)
    asked = [call.request.url.path for call in world.internet.calls]
    assert asked.count(f"/v1/pages/{service.first}") <= 2, "one read for all of its comments"
    assert f"/v1/databases/{database}" in asked


@pytest.mark.parametrize("lose", [_unshare, _trash])
async def test_what_is_really_gone_is_removed(world: World, lose: Callable[[Notion], None]) -> None:
    service, tenant = await _synced(world)
    service.left_out = {service.first, service.second}
    lose(service)
    _forget(service, service.first)
    result = await world.sync_ok(tenant, full=True)
    assert result.items_deleted == 3  # the page and its two comments; the other page stays
    await world.check(tenant)


async def test_the_rest_is_asked_about_in_later_runs(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "connector_sync_missing_checks_per_run", 2)
    service, tenant = await _synced(world)
    pages = [i for i, entry in service.entries.items() if entry["object"] == "page"]
    service.left_out = set(pages)
    for page in pages:
        del service.entries[page]
        _forget(service, page)
    total = len(pages) + 2
    removed = [(await world.sync_ok(tenant, full=True)).items_deleted for _ in range(4)]
    assert max(removed) == 2
    assert sum(removed) == total
    await world.check(tenant)


@pytest.mark.parametrize(
    ("status", "code", "ending"),
    [(403, "restricted_resource", "failed"), (400, "validation_error", "completed")],
)
async def test_an_unclear_answer_removes_nothing(
    world: World, status: int, code: str, ending: str
) -> None:
    service, tenant = await _synced(world)
    service.left_out = {service.second}
    path = f"/v1/pages/{service.second}"
    world.internet.faults = [
        Fault(lambda call, clock: _error(status, code), lambda call: call.request.url.path == path)
    ]
    result = await world.sync(tenant, full=True)
    assert cast(str, result.status) == ending
    assert result.items_deleted == 0
    await world.check(tenant)


async def test_an_expired_token_is_refreshed_while_asking(world: World) -> None:
    service, tenant = await _synced(world)
    service.left_out = {service.second}
    path = f"/v1/pages/{service.second}"
    world.internet.faults = [
        Fault(
            lambda call, clock: service.unauthorized(), lambda call: call.request.url.path == path
        )
    ]
    assert (await world.sync_ok(tenant, full=True)).items_deleted == 0
    assert service.auth.refreshes == 1
    await world.check(tenant)
