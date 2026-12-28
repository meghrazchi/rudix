"""What only Notion has: chosen entries with everything below them, and access it never tells."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from app.models.connector import ConnectorConnection
from app.models.connector_sync import ConnectorSyncJob
from tests.connector_simulation.providers.notion import Notion
from tests.connector_simulation.service import UNKNOWN, Expect
from tests.connector_simulation.world import Tenant, World

pytestmark = pytest.mark.timeout(60)


async def _synced(world: World, service: Notion) -> Tenant:
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    return tenant


async def test_every_page_is_closed_under_the_enforced_policy(world: World) -> None:
    service = Notion("alpha")
    tenant = await _synced(world, service)
    assert (await world.connection(tenant)).source_access_policy == "enforced"
    held = await world.held(tenant)
    assert {item.readers for item in held.values()} == {UNKNOWN}
    assert service.elsewhere not in held


async def test_a_page_moves_out_and_back_in(world: World) -> None:
    service = Notion("alpha")
    tenant = await _synced(world, service)
    want = service.expected[service.second]
    service.move()
    await world.sync_ok(tenant)
    await world.check(tenant)
    service.entries[service.second]["parent"] = service.top
    service.expected[service.second] = want
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_what_is_below_a_moved_page_goes_with_it(world: World) -> None:
    """Only the parent has a new time of change; the page below it stays the same."""
    service = Notion("alpha")
    below = service._page("Below", service.own("deep"), {"type": "page_id", "page_id": ""})
    service.entries[below]["parent"]["page_id"] = service.second
    tenant = await _synced(world, service)
    service.move()
    del service.expected[below]
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize("full", [False, True])
async def test_a_chosen_page_is_not_shared_any_more(world: World, full: bool) -> None:
    """What is below it is removed too, as nothing leads to the chosen page now."""
    service = Notion("alpha")
    tenant = await _synced(world, service)
    keep = {i for i, want in service.expected.items() if want.title in ("Customers", "Acme")}
    del service.entries[service.first]
    service.expected = {i: want for i, want in service.expected.items() if i in keep}
    for page in list(service.entries):
        if page not in keep and page != service.elsewhere:
            del service.entries[page]
    await world.sync_ok(tenant, full=full)
    if not full:
        await world.sync_ok(tenant, full=True)
    await world.check(tenant)


async def test_two_workspaces_stay_apart(world: World) -> None:
    services = [Notion("alpha"), Notion("beta")]
    tenants = [await _synced(world, service) for service in services]
    services[0].move()
    for tenant in tenants:
        await world.sync_ok(tenant)
        await world.check(tenant)


# --- connections from before there was a list to choose from --------------------------------------


async def _as_before(world: World, tenant: Tenant) -> None:
    async with world.sessions() as session, session.begin():
        connection = await session.get_one(ConnectorConnection, tenant.connection_id)
        connection.source_access_policy = "record_only"


async def _scope(world: World, tenant: Tenant) -> str:
    async with world.sessions() as session:
        jobs = select(ConnectorSyncJob).where(
            ConnectorSyncJob.connection_id == tenant.connection_id
        )
        [job] = await session.scalars(jobs)
        return str((job.cursor_json or {})["scope"])


async def test_an_older_choice_keeps_its_meaning(world: World) -> None:
    """Only the page itself and the database with its pages, and the same position as before."""
    service = Notion("alpha")
    table = service.settings["page_ids"][1].partition(":")[2]
    service.settings.update(page_ids=[service.first], database_ids=[table])
    wanted = {"Handbook", "Customers", "Acme"}
    service.expected = {
        i: want
        for i, want in service.expected.items()
        if want.title in wanted or i.startswith("comment:")
    }
    tenant = await _synced(world, service)
    await _as_before(world, tenant)
    assert await _scope(world, tenant) == f"pages {service.first} databases {table}"
    service.rename()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert (await world.connection(tenant)).source_access_policy == "record_only"


async def test_an_older_connection_without_a_choice_reads_everything(world: World) -> None:
    service = Notion("alpha")
    chosen = dict(service.settings)
    tenant = await world.connect(service)
    await world.make_older(tenant)
    await _choose(world, tenant, [])
    for entry in service.entries.values():
        if entry["id"] not in service.expected:
            title = service._title_of(entry)
            service.expected[entry["id"]] = Expect(title, UNKNOWN)
    await world.sync_ok(tenant)
    await _as_before(world, tenant)
    held = await world.held(tenant)
    assert set(held) == set(service.expected)

    # A choice now removes what is not below it: the first sync notices it, the second one is a
    # full pass.
    await _choose(world, tenant, chosen["page_ids"])
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    held = await world.held(tenant)
    assert service.elsewhere not in held and service.second in held


async def _choose(world: World, tenant: Tenant, entries: list[str]) -> None:
    async with world.sessions() as session, session.begin():
        await world.setup.change(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            user_id=tenant.user_id,
            settings={"page_ids": entries},
        )
