"""What only Amazon S3 does: a wait without a given time, and another folder of the bucket."""

from __future__ import annotations

import pytest

from tests.connector_simulation.providers.amazon_s3 import AmazonS3
from tests.connector_simulation.test_trouble import on_list
from tests.connector_simulation.wire import Fault
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)


async def test_slow_down_is_waited_out(world: World) -> None:
    service = AmazonS3("alpha")
    tenant = await world.connect(service)
    world.internet.faults = [Fault(lambda call, clock: service.rate_limited(0), on_list(service))]
    await world.sync_ok(tenant)
    assert 60 <= world.internet.clock.ahead < 70
    await world.check(tenant)


async def test_another_folder_replaces_the_documents(world: World) -> None:
    service = AmazonS3("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    async with world.sessions() as session, session.begin():
        await world.setup.change(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            user_id=tenant.user_id,
            settings={"prefix": "handbook/travel"},
        )
    kept = {service._id(f"handbook/travel/{name}.txt") for name in ("Flights", "Hotels")}
    service.expected = {item: want for item, want in service.expected.items() if item in kept}
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
