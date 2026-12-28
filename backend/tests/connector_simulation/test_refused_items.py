"""What a source refuses to a working sign-in must not stay readable in Rudix."""

from __future__ import annotations

import pytest

from tests.connector_simulation.providers.productboard import Productboard
from tests.connector_simulation.providers.shortcut import Shortcut
from tests.connector_simulation.service import Service
from tests.connector_simulation.wire import Answer, Call, Fault
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)


def _epics(call: Call) -> bool:
    return "/epics" in call.path


def _notes(call: Call) -> bool:
    return call.path.startswith("/v2/notes")


@pytest.mark.parametrize(
    ("service", "refused", "prefix"),
    [(Shortcut("alpha"), _epics, "epic:"), (Productboard("alpha"), _notes, "note:")],
    ids=["shortcut", "productboard"],
)
async def test_refused_items_leave(
    world: World, service: Service, refused: object, prefix: str
) -> None:
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    before = await world.held(tenant)
    assert any(key.startswith(prefix) for key in before)
    world.internet.faults = [Fault(lambda *_: Answer(403, json={}), refused, times=1000)]  # type: ignore[arg-type]
    await world.sync_ok(tenant, full=True)
    held = await world.held(tenant)
    assert set(held) == {key for key in before if not key.startswith(prefix)}
    world.internet.faults = []
    await world.sync_ok(tenant, full=True)
    assert set(await world.held(tenant)) == set(before)
