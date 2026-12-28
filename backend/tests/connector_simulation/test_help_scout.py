"""Help Scout: a collection or inbox that is refused must not keep its readers."""

from __future__ import annotations

import pytest

from tests.connector_simulation.providers.help_scout import HelpScout
from tests.connector_simulation.wire import Fault, fault_reply
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)


@pytest.mark.parametrize("full", [False, True], ids=["changes", "full pass"])
async def test_a_refused_collection_and_inbox_close(world: World, full: bool) -> None:
    service = HelpScout("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    before = dict(service.expected)

    lost = service.refuse("c2", 12)
    assert len(lost) == 2
    await world.sync_ok(tenant, full=full)
    await world.check(tenant)

    service.refused.clear()
    service.expected.update(before)
    await world.sync_ok(tenant, full=full)
    await world.check(tenant)


@pytest.mark.parametrize("trouble", ["429", "503", "timeout"])
@pytest.mark.parametrize("route", ["articles", "talks"])
async def test_a_list_in_trouble_removes_nothing(world: World, route: str, trouble: str) -> None:
    service = HelpScout("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    before = await world.held(tenant)
    reply = (
        (lambda call, clock: service.rate_limited(1800))
        if trouble == "429"
        else fault_reply(trouble)
    )
    world.internet.faults = [
        Fault(reply, lambda call: service.route_name(call) == route, times=1000)
    ]
    run_id = await world.queue(tenant)
    await world.work(tenant, run_id)
    held = await world.held(tenant)
    assert {key: item.readers for key, item in held.items()} == {
        key: item.readers for key, item in before.items()
    }
