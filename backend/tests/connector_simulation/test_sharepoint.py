"""SharePoint: closed libraries, a missing consent, and connections from before readers were read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, update

from app.domains.connectors.schemas.access import SourceAccessPolicy
from app.domains.connectors.services.setup_schema import MUST_CHOOSE
from app.models.connector import ConnectorConnection
from app.models.connector_access import ExternalItemAccess, ExternalPrincipal
from app.models.connector_credential import ConnectorCredential
from app.models.connector_sync import ConnectorSyncJob
from tests.connector_simulation.graph import stable_id
from tests.connector_simulation.providers.microsoft_sharepoint_onedrive import SharePoint
from tests.connector_simulation.service import UNKNOWN
from tests.connector_simulation.wire import Answer, Fault, fault_reply
from tests.connector_simulation.world import Tenant, World

pytestmark = pytest.mark.timeout(60)


async def _connected(world: World) -> tuple[SharePoint, Tenant]:
    service = SharePoint("alpha")
    tenant = await world.connect(service)
    return service, tenant


async def _change(world: World, tenant: Tenant, **settings: Any) -> list[str]:
    """Returns what the connection still has to choose."""
    async with world.sessions() as session, session.begin():
        return await world.setup.change(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            user_id=tenant.user_id,
            settings=settings,
        )


async def _connected_before(world: World) -> tuple[SharePoint, Tenant]:
    """A connection from before new ones had to choose their sites."""
    service, tenant = await _connected(world)
    async with world.sessions() as session, session.begin():
        found = await session.scalars(
            select(ConnectorCredential).filter_by(connection_id=tenant.connection_id)
        )
        for credential in found:
            marks = dict(credential.metadata_json or {})
            assert marks.pop(MUST_CHOOSE) is True
            credential.metadata_json = marks
    return service, tenant


async def test_new_connections_follow_the_permissions(world: World) -> None:
    _, tenant = await _connected(world)
    connection = await world.connection(tenant)
    assert connection.source_access_policy == SourceAccessPolicy.enforced.value


@pytest.mark.parametrize("entra", [True, False])
@pytest.mark.parametrize("sharepoint", [True, False])
async def test_without_the_consent_of_an_administrator_groups_are_closed(
    world: World, entra: bool, sharepoint: bool
) -> None:
    """Members of Microsoft 365 groups and of the groups of a site: each has its own consent."""
    service, tenant = await _connected(world)
    service.groups_allowed, service.auth.sharepoint_allowed = entra, sharepoint
    service._share()
    await world.sync_ok(tenant)
    await world.check(tenant)
    everyone = {service.person(name) for name in ("olga", "vera", "paul", "sara")}
    readers = service.expected[service.restricts()].readers
    want = {service.person("olga")}
    want |= {service.person(name) for name in ("vera", "paul")} if entra else set()
    want |= {service.person("sara")} if sharepoint else set()
    assert readers == want
    # Allowed later: the next sync reads the members, without a full pass.
    service.groups_allowed = service.auth.sharepoint_allowed = True
    service._share()
    assert service.expected[service.restricts()].readers == everyone
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_who_leaves_a_group_of_the_site_is_out_with_the_next_sync(world: World) -> None:
    service, tenant = await _connected(world)
    await world.sync_ok(tenant)
    service.visitors = []
    service._share()
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_a_right_lost_on_one_file_is_gone_with_the_next_sync(world: World) -> None:
    """Graph does not report the file as changed. No text is read again for it."""
    service, tenant = await _connected(world)
    await world.sync_ok(tenant)
    service.grants[service.first] = [service.person_grant("olga", "owner")]
    service._share()
    tenant.adapter.downloads.clear()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert tenant.adapter.downloads == []


async def test_the_address_of_a_deleted_account_opens_nothing(world: World) -> None:
    """The file still lists the account. The address can belong to somebody else by now."""
    service, tenant = await _connected(world)
    service.grants[service.first] = [service.person_grant("ivan"), service.person_grant("olga")]
    await world.sync_ok(tenant)
    assert service.person("ivan") in (await world.held(tenant))[service.restricts()].readers
    service.left.add("ivan")
    await world.sync_ok(tenant)
    readers = {service.person("olga"), stable_id(service.name, "ivan")}
    assert (await world.held(tenant))[service.restricts()].readers == readers


@pytest.mark.parametrize("must_choose", [True, False])
async def test_a_lost_right_ends_although_the_sync_fails(world: World, must_choose: bool) -> None:
    connected = _connected if must_choose else _connected_before
    service, tenant = await connected(world)
    await world.sync_ok(tenant)
    missing = await _change(world, tenant, site_ids=[])
    assert missing == (["site_ids"] if must_choose else [])
    service.grants[service.first] = [service.person_grant("olga", "owner")]
    assert (await world.sync(tenant)).status == "failed"
    held = await world.held(tenant)
    assert held[service.restricts()].readers == {service.person("olga")}
    assert set(held) == set(service.expected), "nothing is removed"


async def test_members_of_groups_end_when_nobody_signs_in_again(world: World) -> None:
    """Every sync after the first refusal ends at once, and still lets old members go."""
    service, tenant = await _connected(world)
    await world.sync_ok(tenant)
    service.auth.end_access()
    assert (await world.sync(tenant)).status == "failed"
    assert (await world.connection(tenant)).status == "error"
    ours = {"connection_id": tenant.connection_id, "kind": "group"}
    for days, members in ((6, {"vera", "paul", "sara"}), (8, set[str]())):
        async with world.sessions() as session, session.begin():
            read_at = datetime.now(UTC) - timedelta(days=days)
            await session.execute(
                update(ExternalPrincipal).filter_by(**ours).values(members_synced_at=read_at)
            )
        assert (await world.sync(tenant)).status == "failed"
        readers = (await world.held(tenant))[service.restricts()].readers
        assert readers == {service.person(name) for name in {"olga", *members}}


async def test_a_library_that_is_closed_leaves(world: World) -> None:
    service, tenant = await _connected(world)
    await world.sync_ok(tenant)
    before = dict(service.expected)
    service.closed.add(service.archive)
    lost = [key for key in service.expected if f":{service.archive}:" in key]
    assert len(lost) == 2
    for key in lost:
        del service.expected[key]
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
    service.closed.clear()
    service.expected.update(before)
    await world.sync_ok(tenant)
    await world.check(tenant)


@pytest.mark.parametrize("kind", ["503", "timeout"])
async def test_trouble_with_permissions_opens_nothing(world: World, kind: str) -> None:
    """The run fails or waits; what is stored keeps its readers."""
    _, tenant = await _connected(world)
    await world.sync_ok(tenant)
    before = await world.held(tenant)
    trouble = Fault(fault_reply(kind), lambda call: call.path.endswith("/permissions"), times=1000)
    world.internet.faults = [trouble]
    assert (await world.sync(tenant, full=True)).status != "completed"
    assert trouble.hits and await world.held(tenant) == before
    world.internet.faults = []
    await world.recover(tenant)
    await world.check(tenant)


async def test_permissions_that_are_refused_close_the_files(world: World) -> None:
    _, tenant = await _connected(world)
    await world.sync_ok(tenant)
    refused = Fault(
        lambda call, clock: Answer(403, json={"error": {"code": "accessDenied"}}),
        lambda call: call.path.endswith("/permissions"),
        times=1000,
    )
    world.internet.faults = [refused]
    await world.sync_ok(tenant, full=True)
    assert {item.readers for item in (await world.held(tenant)).values()} == {UNKNOWN}


async def test_an_old_connection_gets_readers_and_keeps_its_policy(world: World) -> None:
    """Settings with IDs, a position in the old form, and no readers: nobody sets it up again."""
    chosen = [f"drive:b!alpha-{part}" for part in ("docs", "archive")]
    service, tenant = await _connected_before(world)
    assert await _change(world, tenant, site_ids=[], drive_ids=chosen) == []
    await world.sync_ok(tenant)
    ours = {"connection_id": tenant.connection_id}
    async with world.sessions() as session, session.begin():
        await session.execute(
            update(ConnectorConnection)
            .where(ConnectorConnection.id == tenant.connection_id)
            .values(source_access_policy=SourceAccessPolicy.record_only.value)
        )
        await session.execute(delete(ExternalItemAccess).filter_by(**ours))
        for job in await session.scalars(select(ConnectorSyncJob).filter_by(**ours)):
            assert job.cursor_json["links"]
            old = ("drive_queue", "drive_index", "drive_cursor", "links", "done")
            job.cursor_json = {name: job.cursor_json[name] for name in old}
    tenant.adapter.downloads.clear()
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
    documents = [item for item in tenant.adapter.downloads if service.expected[item].has_document]
    assert documents == [], "no file is read again"
    connection = await world.connection(tenant)
    assert connection.source_access_policy == SourceAccessPolicy.record_only.value


async def test_a_connection_without_any_choice_says_so_and_keeps_its_files(world: World) -> None:
    _, tenant = await _connected_before(world)
    await world.sync_ok(tenant)
    before = await world.held(tenant)
    assert await _change(world, tenant, site_ids=[]) == []
    run = await world.sync(tenant, full=True)
    assert run.status == "failed" and "Choose what to sync first" in str(run.error_message)
    assert await world.held(tenant) == before
