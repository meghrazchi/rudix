"""Files that are read after a restart, when the adapter remembers nothing of the listing."""

from __future__ import annotations

import pytest

from app.core.config import settings
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.world import World

pytestmark = pytest.mark.timeout(60)


@pytest.mark.parametrize("later", [False, True])
async def test_a_file_needs_no_second_listing(
    world: World, later: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The id of a Cloud Storage file is a digest; its path comes with the listed item, right
    after the page and from the stored item at the end of the run."""
    service = SIMULATIONS["google_cloud_storage"]("alpha")
    tenant = await world.connect(service)
    if later:
        monkeypatch.setattr(settings, "connector_sync_page_download_seconds", -1)
    lists: list[int] = []

    def count() -> int:
        return sum(
            call.path == f"/storage/v1/b/{service.bucket}/o" for call in world.internet.calls
        )

    # The adapter forgets everything before this download.
    last = service._id("docs/travel/Trains.txt")
    tenant.adapter.meanwhile = (last, lambda: lists.append(count()))
    await world.sync_ok(tenant)
    assert lists == [count()] and count() >= service.pages
    await world.check(tenant)
