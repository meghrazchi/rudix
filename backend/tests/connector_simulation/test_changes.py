"""What is synced: the first sync, quiet syncs, and every kind of change."""

from __future__ import annotations

import pytest

from app.core.config import settings
from tests.connector_simulation.registry import SIMULATIONS
from tests.connector_simulation.service import CHANGES, UNKNOWN, Arrives
from tests.connector_simulation.world import Stopped, World

ALL = sorted(SIMULATIONS)
pytestmark = pytest.mark.timeout(60)


@pytest.mark.parametrize("key", ALL)
async def test_first_sync_finds_everything(world: World, key: str) -> None:
    tenant = await world.connect(SIMULATIONS[key]("alpha"))
    result = await world.sync_ok(tenant)
    await world.check(tenant)
    assert result.items_upserted >= len(tenant.service.expected)
    assert tenant.adapter.pages == tenant.service.pages, "declare the new number of pages"


@pytest.mark.parametrize("key", ALL)
async def test_quiet_syncs_do_nothing(world: World, key: str) -> None:
    """A sync without changes, then a full pass: nothing written, nothing downloaded."""
    tenant = await world.connect(SIMULATIONS[key]("alpha"))
    await world.sync_ok(tenant)
    before = await world.held(tenant)
    tenant.adapter.downloads.clear()
    for full in (False, False, True):
        result = await world.sync_ok(tenant, full=full)
        # The engine counts items without a document, such as folders, whenever they are listed:
        # in every full pass, and in a delta of a service without a change log.
        bare = sum(not want.has_document for want in tenant.service.expected.values())
        assert result.items_upserted == bare if full else result.items_upserted in (0, bare)
        assert result.items_deleted == 0
        # A file that cannot be used is looked at again in a full pass, no document is read again.
        expected = tenant.service.expected
        assert not [item for item in tenant.adapter.downloads if expected[item].has_document]
    assert await world.held(tenant) == before
    await world.check(tenant)


@pytest.mark.parametrize(
    ("key", "change"),
    [(key, change) for key in ALL for change in CHANGES if change in SIMULATIONS[key].arrives],
)
async def test_change_arrives(world: World, key: str, change: str) -> None:
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    getattr(service, change)()
    when = service.arrives[change]
    if when is Arrives.second:
        await world.sync_ok(tenant)
    await world.sync_ok(tenant, full=when is Arrives.full)
    await world.check(tenant)
    # A later full pass agrees with what the changes said.
    await world.sync_ok(tenant, full=True)
    await world.check(tenant)


@pytest.mark.parametrize("later", [False, True])
@pytest.mark.parametrize("key", [key for key in ALL if SIMULATIONS[key].narrows])
async def test_text_that_is_closed_meanwhile(
    world: World, key: str, later: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An item gets fewer readers and a new text after it was listed and before it is read, at
    once or at the end of the run: the old readers must not get the text."""
    service = SIMULATIONS[key]("alpha")
    service.open_up()
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    service.edit()
    secret = ""

    def restrict() -> None:
        nonlocal secret
        secret = service.restrict()

    item_id = service.restricts()
    tenant.adapter.meanwhile = (item_id, restrict)
    if later:
        monkeypatch.setattr(settings, "connector_sync_page_download_seconds", -1)
    await world.sync_ok(tenant)
    have = (await world.held(tenant))[item_id]
    assert secret and secret in (have.content or b"").decode(), "the text was not read again"
    allowed = service.expected[item_id].readers
    assert isinstance(allowed, frozenset)
    assert have.readers == UNKNOWN or set(have.readers) <= allowed
    # The next sync agrees with the service again.
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize(
    ("key", "page"),
    [(key, page) for key in ALL for page in range(1, SIMULATIONS[key].pages + 1)],
)
async def test_stop_and_go_on(world: World, key: str, page: int) -> None:
    """The worker dies before a page; a new one, with an empty memory, goes on from there."""
    tenant = await world.connect(SIMULATIONS[key]("alpha"))
    run_id = await world.queue(tenant)
    with pytest.raises(Stopped):
        await world.work(tenant, run_id, stop_before_page=page)
    tenant.adapter.forget()
    result = await world.work(tenant, run_id)
    assert result.status == "completed", result.error_message
    assert tenant.adapter.pages == tenant.service.pages - page + 1, "it started over"
    await world.check(tenant)


@pytest.mark.parametrize("key", ALL)
async def test_stop_and_go_on_with_changes(world: World, key: str) -> None:
    """The same in the middle of reading changes."""
    service = SIMULATIONS[key]("alpha")
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    changes = [change for change in ("edit", "new") if change in service.arrives]
    for change in changes:
        getattr(service, change)()
    for page in range(1, 4):
        run_id = await world.queue(tenant)
        try:
            await world.work(tenant, run_id, stop_before_page=page)
        except Stopped:
            tenant.adapter.forget()
            assert (await world.work(tenant, run_id)).status == "completed"
    if Arrives.full in [service.arrives[change] for change in changes]:
        await world.sync_ok(tenant, full=True)
    await world.check(tenant)
