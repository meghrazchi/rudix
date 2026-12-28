"""GitBook through the real sync path: conditional site sections and lost spaces."""

from __future__ import annotations

from typing import Any

import pytest

from tests.connector_simulation.conftest import world  # noqa: F401
from tests.connector_simulation.providers.gitbook import GitBook
from tests.connector_simulation.service import PUBLIC, Expect
from tests.connector_simulation.wire import Answer, Fault
from tests.connector_simulation.world import Tenant, World

pytestmark = pytest.mark.timeout(60)


async def _synced(world: World) -> tuple[GitBook, Tenant]:  # noqa: F811
    service = GitBook("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    return service, tenant


def _forget(service: GitBook, space: str) -> None:
    for item_id in [i for i in service.expected if i.startswith(f"{space}:")]:
        del service.expected[item_id]


def _close(service: GitBook, space: str, status: int) -> None:
    """The token may not read the space any more; the list may still name it."""
    for name in ("permissions/aggregate", "content/pages"):
        _answer(service, f"/v1/spaces/{space}/{name}", status)


def _answer(service: Any, path: str, status: int, times: int = 1000) -> None:
    service.world.internet.faults.append(
        Fault(
            lambda call, clock: Answer(status, json={}),
            lambda call: call.path == path,
            times=times,
        )
    )


async def test_a_section_condition_keeps_a_space_of_a_public_site_closed(
    world: World,  # noqa: F811
) -> None:
    service, tenant = await _synced(world)
    assert service.expected[service.first].readers != PUBLIC
    # The condition is taken off: now it is on the open web.
    service.conditions.clear()
    for item_id, expect in list(service.expected.items()):
        if item_id.startswith("sp-help:"):
            service.expected[item_id] = Expect(expect.title, PUBLIC, expect.text)
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize("status", [403, 404])
@pytest.mark.parametrize("listed", [True, False])
async def test_a_lost_space_leaves_in_one_sync_and_comes_back(
    world: World,  # noqa: F811
    status: int,
    listed: bool,
) -> None:
    service, tenant = await _synced(world)
    service.world = world
    kept = dict(service.expected)
    row = service.spaces["sp-help"]
    _close(service, "sp-help", status)
    if not listed:
        del service.spaces["sp-help"]
        _answer(service, "/v1/spaces/sp-help", status)
    _forget(service, "sp-help")
    result = await world.sync_ok(tenant)
    assert result.items_deleted == 3
    await world.check(tenant)

    world.internet.faults.clear()
    service.spaces["sp-help"] = row
    service.expected.update(kept)
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_a_page_list_that_cannot_be_read_does_not_keep_old_readers(
    world: World,  # noqa: F811
) -> None:
    service, tenant = await _synced(world)
    service.world = world
    kept = dict(service.expected)
    _answer(service, "/v1/spaces/sp-help/content/pages", 400)
    result = await world.sync_ok(tenant)
    assert result.items_deleted == 0
    await world.check(tenant)

    service.roles["sp-help"].remove("olga")
    _forget(service, "sp-help")
    result = await world.sync_ok(tenant)
    assert result.items_deleted == 3
    await world.check(tenant)

    world.internet.faults.clear()
    service.expected.update(kept)
    service._expect_space("sp-help")
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize("status", [429, 503])
async def test_a_temporary_error_on_a_space_removes_nothing(
    world: World,  # noqa: F811
    status: int,
) -> None:
    service, tenant = await _synced(world)
    service.world = world
    # A limit is waited out; an outage that stays fails the run.
    times = 2 if status == 429 else 1000
    _answer(service, "/v1/spaces/sp-help/permissions/aggregate", status, times)
    result = await world.sync(tenant)
    assert result.items_deleted == 0
    world.internet.faults.clear()
    await world.check(tenant)
