"""What only Google Drive has: groups that need an administrator, limited folders, restrictions
of a shared drive, one change log per drive, and connections from before readers were read."""

from __future__ import annotations

from dataclasses import replace
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import select

from app.models.connector import ConnectorConnection
from app.models.connector_sync import ConnectorSyncJob
from tests.connector_simulation.providers.google_drive import GROUPS, USERS, GoogleDrive
from tests.connector_simulation.service import Expect
from tests.connector_simulation.world import Tenant, World

pytestmark = pytest.mark.timeout(60)


_SCOPES = [*GoogleDrive.sign_in.scopes, GROUPS, USERS]


class WithGroups(GoogleDrive):
    """The sign-in with the box for groups ticked."""

    requested_scopes = _SCOPES
    sign_in = replace(
        GoogleDrive.sign_in,
        scopes=tuple(_SCOPES),
        answer=lambda: {"scope": " ".join(_SCOPES)},
    )


async def _connect(world: World, service: GoogleDrive) -> Tenant:
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    return tenant


async def _readers(world: World, tenant: Tenant, item_id: str) -> Any:
    return (await world.held(tenant))[item_id].readers


def _with_directory(name: str = "alpha") -> GoogleDrive:
    service = WithGroups(name)
    service.directory = True
    service.update_readers()
    return service


async def test_group_members_come_and_go_without_a_change_of_a_file(world: World) -> None:
    service = _with_directory()
    tenant = await _connect(world, service)
    olga, dan, gino, ann = map(service.person, ("olga", "dan", "gino", "ann"))
    assert await _readers(world, tenant, service.offer) == {olga, dan, gino}

    [team] = service.groups
    service.groups[team] = [
        service._member("ann"),
        service._member("carl", status="SUSPENDED"),
        service._member("nested", type="GROUP"),
    ]
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert await _readers(world, tenant, service.offer) == {olga, dan, ann}


@pytest.mark.parametrize("kind", [GoogleDrive, WithGroups], ids=["no scope", "no administrator"])
async def test_a_group_nobody_may_read_gives_nobody_access(
    world: World, kind: type[GoogleDrive]
) -> None:
    service = kind("alpha")
    tenant = await _connect(world, service)
    assert await _readers(world, tenant, service.offer) == set(map(service.person, ("olga", "dan")))


async def test_a_file_the_whole_domain_can_find(world: World) -> None:
    service = _with_directory()
    domain = f"{service.name}.example.test"
    user = {"primaryEmail": service.person("uma"), "suspended": False, "archived": False}
    service.users[domain] = [{"id": "5", **user}]
    row = {"id": "d2", "type": "domain", "role": "reader", "domain": domain}
    service.share(service.offer, {**row, "allowFileDiscovery": True})
    service.update_readers()
    tenant = await _connect(world, service)
    assert service.person("uma") in await _readers(world, tenant, service.offer)


async def test_a_folder_gets_limited_access(world: World) -> None:
    service = GoogleDrive("alpha")
    folder = service._add("Salaries", service.files[service.inner]["mimeType"], service.sales)
    service.expected[folder] = Expect("Salaries", service.readers(folder))
    pay = service._file("Pay.txt", "Much", "text/plain", folder)
    tenant = await _connect(world, service)
    assert await _readers(world, tenant, pay) == set(map(service.person, ("olga", "dan")))

    service.limited.add(folder)
    service.share(folder, service._share("lea"))
    service.sharing_changed(folder)
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert await _readers(world, tenant, pay) == set(map(service.person, ("olga", "lea")))


async def test_my_drive_folder_tells_no_entries_for_its_files(world: World) -> None:
    """The folder alone is in the log; the files below it still get the new readers."""
    service = GoogleDrive("alpha")
    tenant = await _connect(world, service)
    service.share(service.chosen, service._share("nora"))
    entries = len(service.logs[""])
    service.sharing_changed(service.chosen)
    assert len(service.logs[""]) == entries + 1
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert service.person("nora") in await _readers(world, tenant, service.first)


async def test_a_folder_above_the_chosen_one_is_shared(world: World) -> None:
    service = GoogleDrive("alpha")
    above = service._add("Above", service.files[service.chosen]["mimeType"], service.root)
    service.files[service.chosen]["parents"] = [above]
    service.share(above, service._share("nora"))
    service.update_readers()
    tenant = await _connect(world, service)
    assert service.person("nora") in await _readers(world, tenant, service.first)
    service.shares[above] = []
    service.sharing_changed(above)
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert service.person("nora") not in await _readers(world, tenant, service.first)


@pytest.mark.parametrize("trash", [False, True], ids=["moved out", "in the trash"])
async def test_a_folder_leaves_with_everything_in_it(world: World, trash: bool) -> None:
    """Only the folder is in the log."""
    service = GoogleDrive("alpha")
    tenant = await _connect(world, service)
    below = [key for key in service.files if service.inner in service._above(key)]
    assert len(below) == 3
    if trash:
        service.files[service.inner]["trashed"] = True
        for item in below:
            service.files[item]["trashed"] = True
    else:
        service.files[service.inner]["parents"] = [service.outside]
    service._changed(service.inner)
    for item in (service.inner, *below):
        del service.expected[item]
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_a_drive_is_limited_to_its_members(world: World) -> None:
    service = GoogleDrive("alpha")
    tenant = await _connect(world, service)
    assert service.person("paul") in await _readers(world, tenant, service.plan)
    service.drives[service.sales]["restrictions"]["driveMembersOnly"] = True
    service.logs[service.sales].append({"changeType": "drive", "driveId": service.sales})
    service.update_readers()
    # The first sync notices it, the second one is a full pass.
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert await _readers(world, tenant, service.plan) == set(map(service.person, ("olga", "dan")))


async def test_the_account_loses_a_shared_drive(world: World) -> None:
    service = GoogleDrive("alpha")
    tenant = await _connect(world, service)
    inside = {service.offer, service.plan}
    del service.drives[service.sales], service.logs[service.sales]
    for item in inside:
        del service.files[item], service.expected[item]
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_two_organizations_with_the_same_group_address(world: World) -> None:
    """Each connection has members of its own, also when the address is the same."""
    services = [_with_directory(name) for name in ("alpha", "beta")]
    [team], [other] = (list(service.groups) for service in services)
    services[1].groups[team] = services[1].groups.pop(other)
    for row in services[1].shares[services[1].sales]:
        if row["type"] == "group":
            row["emailAddress"] = team
    services[1].update_readers()
    tenants = [await _connect(world, service) for service in services]
    for tenant, service in zip(tenants, services, strict=True):
        held = await _readers(world, tenant, service.offer)
        assert held == set(map(service.person, ("olga", "dan", "gino")))


async def _as_before(world: World, connection_id: UUID, cursor: dict[str, Any]) -> None:
    """The rows a connection has that was made before the readers were read."""
    async with world.sessions() as session, session.begin():
        connection = await session.get_one(ConnectorConnection, connection_id)
        connection.source_access_policy = "record_only"
        jobs = select(ConnectorSyncJob).where(ConnectorSyncJob.connection_id == connection_id)
        for job in await session.scalars(jobs):
            job.cursor_json = cursor


async def test_an_older_connection_goes_on(world: World) -> None:
    """The next sync reads all readers, no document again, and nobody's access changes."""
    service = GoogleDrive("alpha")
    tenant = await _connect(world, service)
    scope = ",".join(sorted(service.settings["folder_ids"]))
    await _as_before(world, tenant.connection_id, {"changes": "77", "scope": scope})
    tenant.adapter.downloads.clear()
    service.share(service.first, service._share("nora"))
    service.update_readers()
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
    texts = {item for item, want in service.expected.items() if want.has_document}
    assert not texts & set(tenant.adapter.downloads)
    assert (await world.connection(tenant)).source_access_policy == "record_only"
    assert service.person("nora") in await _readers(world, tenant, service.first)


async def test_an_older_connection_without_a_choice_goes_on(world: World) -> None:
    service = GoogleDrive("alpha")
    tenant = await world.connect(service)
    await world.make_older(tenant)
    async with world.sessions() as session, session.begin():
        await world.setup.change(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            user_id=tenant.user_id,
            settings={"folder_ids": []},
        )
    await world.sync_ok(tenant)
    held = set(await world.held(tenant))
    assert {service.first, service.outside} <= held
    assert service.offer not in held, "shared drives were not chosen"


async def test_a_person_is_named_and_in_a_group(world: World) -> None:
    """The two lists of Google have other ids for the same person; both ways in count."""
    service = _with_directory()
    [team] = service.groups
    service.groups[team].append(service._member("paul"))
    service.update_readers()
    tenant = await _connect(world, service)
    assert service.person("paul") in await _readers(world, tenant, service.plan)
    assert service.person("paul") in await _readers(world, tenant, service.offer)

    # Out of the group again: only the file that names the person stays open.
    service.groups[team].pop()
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert service.person("paul") in await _readers(world, tenant, service.plan)
    assert service.person("paul") not in await _readers(world, tenant, service.offer)


async def test_a_sign_in_with_another_account_reads_everything_again(world: World) -> None:
    """Positions in the change log belong to one account; another one sees other changes."""
    service = GoogleDrive("alpha")
    tenant = await _connect(world, service)
    service.account = "nils"
    service.shares[service.first] = [
        row for row in service.shares[service.first] if row["role"] == "owner"
    ]
    service.shares[service.chosen] = [
        row for row in service.shares[service.chosen] if row["role"] == "owner"
    ]
    # The log of the new account never held this change.
    service.update_readers()
    await world.sign_in_again(tenant)
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert service.person("vera") not in await _readers(world, tenant, service.first)


async def test_a_new_connection_reads_nothing_without_a_choice(world: World) -> None:
    service = GoogleDrive("alpha")
    tenant = await world.connect(service, choose=False)
    async with world.sessions() as session, session.begin():
        where = {"organization_id": tenant.org_id, "connection_id": tenant.connection_id}
        assert (await world.setup.setup(session, **where)).missing == ["folder_ids"]
        missing = await world.setup.change(
            session, **where, user_id=tenant.user_id, settings={"include_shared_drives": True}
        )
    assert missing == ["folder_ids"]
    result = await world.sync(tenant)
    assert result.status == "failed"
    assert not await world.held(tenant)
