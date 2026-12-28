"""What only Confluence has: restrictions that hold for everything below a page or folder, roles
and classes of people in a space, anonymous access, several sites, and connections from before
readers were read."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from typing import Any, ClassVar

import pytest
from sqlalchemy import select

from app.domains.connectors.providers.confluence.client import ACCESS_SCOPES
from app.models.connector import ConnectorConnection
from app.models.connector_sync import ConnectorSyncJob
from tests.connector_simulation.providers.confluence import Confluence
from tests.connector_simulation.service import PUBLIC, UNKNOWN, Expect
from tests.connector_simulation.wire import Answer, Call, route
from tests.connector_simulation.world import Tenant, World

pytestmark = pytest.mark.timeout(60)


async def _connect(world: World, service: Confluence) -> Tenant:
    service.update_readers()
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    return tenant


async def _readers(world: World, tenant: Tenant, item_id: str) -> Any:
    return (await world.held(tenant))[item_id].readers


def _deep(service: Confluence) -> tuple[str, str, str, str]:
    """A page, a folder in it, and two pages below that."""
    top = service._page("Top", service.own("at the top"))
    folder = service.folder("Folder", top)
    middle = service._page("Middle", service.own("in the middle"), parent=folder)
    low = service._page("Low", service.own("at the bottom"), parent=middle)
    return top, folder, middle, low


async def test_a_reader_needs_the_space_and_every_restriction(world: World) -> None:
    service = Confluence("alpha")
    top, folder, middle, low = _deep(service)
    service.limits[top] = ({"account-paul", "account-vera", "account-gina"}, set())
    service.limits[folder] = ({"account-gina"}, {"g-lead", "g-team"})
    service.limits[low] = ({"account-olga", "account-vera"}, set())
    tenant = await _connect(world, service)
    vera, paul = map(service.person, ("vera", "paul"))
    # Olga is named on the lowest page only, Paul on the top one only, Gina not in the space.
    assert await _readers(world, tenant, top) == {vera, paul}
    assert await _readers(world, tenant, middle) == {vera}
    assert await _readers(world, tenant, low) == {vera}


async def test_restrictions_without_a_person_in_common_close_the_page(world: World) -> None:
    service = Confluence("alpha")
    top, _, middle, _ = _deep(service)
    service.limits[top] = ({"account-paul"}, set())
    service.limits[middle] = ({"account-vera"}, set())
    tenant = await _connect(world, service)
    assert await _readers(world, tenant, middle) == frozenset()


@pytest.mark.parametrize("level", [0, 1, 2], ids=["page", "folder", "parent"])
async def test_a_new_restriction_above_arrives_with_a_full_pass(world: World, level: int) -> None:
    service = Confluence("alpha")
    family = _deep(service)
    tenant = await _connect(world, service)
    service.limits[family[level]] = (set(), {"g-lead"})
    service.update_readers()
    await world.sync_ok(tenant, full=True)
    await world.check(tenant)
    assert await _readers(world, tenant, family[3]) == {service.person("vera")}


async def test_a_known_restriction_changes_without_a_full_pass(world: World) -> None:
    service = Confluence("alpha")
    top, folder, _, low = _deep(service)
    service.limits[top] = (set(), {"g-team"})
    service.limits[folder] = ({"account-olga", "account-vera"}, set())
    tenant = await _connect(world, service)
    vera = service.person("vera")
    assert await _readers(world, tenant, low) == {vera, "account-olga"}
    service.limits[folder] = ({"account-vera"}, set())
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)
    del service.limits[top], service.limits[folder]
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_people_who_cannot_use_confluence_find_nothing(world: World) -> None:
    """Named in the space, but without access to the product, or with a closed account."""
    service = Confluence("alpha")
    service.viewers["5"] += [("user", f"account-{name}") for name in ("noah", "sam", "robot")]
    tenant = await _connect(world, service)
    readers = await _readers(world, tenant, service.first)
    assert readers == {service.person("vera"), service.person("paul"), "account-olga"}

    service.groups["g-use"].remove("vera")
    service.users["paul"]["accountStatus"] = "closed"
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert await _readers(world, tenant, service.first) == {"account-olga"}


async def test_space_access_is_taken_away(world: World) -> None:
    service = Confluence("alpha")
    tenant = await _connect(world, service)
    service.viewers["5"] = [("user", "account-paul")]
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert await _readers(world, tenant, service.first) == {service.person("paul")}


async def test_a_role_decides_who_views_the_space(world: World) -> None:
    service = Confluence("alpha")
    service.has_roles = True
    service.assigned["5"] = [
        ("role", "all-licensed-users", "r-view"),
        # Paul has a permission of his own, but his role does not include viewing.
        ("user", "account-paul", "r-other"),
    ]
    service.groups["g-use"].remove("paul")
    service.may_use["admin"] = ["g-lead"]
    service.groups["g-lead"].append("paul")
    service.viewers["5"] = [("user", "account-paul")]
    service.update_readers()
    tenant = await _connect(world, service)
    readers = await _readers(world, tenant, service.first)
    assert {service.person("vera"), "account-olga"} <= readers
    assert "account-gina" not in readers, "a guest is not one of all Confluence users"

    service.assigned["5"] = [("user", "account-olga", "r-view")]
    service.viewers["5"] = []
    service.update_readers()
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert await _readers(world, tenant, service.first) == {"account-olga"}


async def test_a_space_that_is_open_to_the_web(world: World) -> None:
    service = Confluence("alpha")
    service.viewers["5"].append(("role", "ANONYMOUS"))
    # The switch of the site is off, so the setting of the space has no effect.
    tenant = await _connect(world, service)
    assert await _readers(world, tenant, service.first) != PUBLIC

    service.anonymous = True
    service.update_readers()
    await world.sync_ok(tenant, full=True)
    await world.check(tenant)
    assert await _readers(world, tenant, service.first) == PUBLIC
    assert await _readers(world, tenant, service.second) == set(
        map(service.person, ("vera", "paul"))
    )

    service.viewers["5"].remove(("role", "ANONYMOUS"))
    service.update_readers()
    # The first sync notices it, the second one is a full pass.
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)


async def test_what_is_above_a_page_cannot_be_read(world: World) -> None:
    service = Confluence("alpha")
    _, folder, middle, low = _deep(service)
    del service.folders[folder]
    service.parents[middle] = folder
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    for page in (middle, low):
        assert await _readers(world, tenant, page) == UNKNOWN


async def test_two_organizations_with_the_same_ids(world: World) -> None:
    """Spaces, groups, and accounts have the same ids at both; the people are not mixed."""
    services = [Confluence("alpha"), Confluence("beta")]
    services[1].groups["g-team"] = ["paul"]
    tenants = [await _connect(world, service) for service in services]
    services[0].groups["g-team"].remove("vera")
    services[0].update_readers()
    for tenant, service in zip(tenants, services, strict=True):
        await world.sync_ok(tenant)
        await world.check(tenant)
        people = await _readers(world, tenant, service.first)
        others = {name for name in people if "@" in name and service.name not in name}
        assert not others


class TwoSites(Confluence):
    """The account can open a second site, which is first in the answer of Atlassian."""

    other: ClassVar[str] = "00000001-6666-7777-8888-999999999999"

    @route("GET", "/oauth/token/accessible-resources")
    def _sites(self, call: Call) -> Answer:
        [site] = super()._sites(call).json()
        second = {**site, "id": self.other, "url": "https://aaa.atlassian.net"}
        return Answer(200, json=[second, site])


async def test_the_chosen_space_names_the_site(world: World) -> None:
    tenant = await _connect(world, TwoSites("alpha"))
    asked = {call.path for call in world.internet.calls if "/ex/confluence/" in call.path}
    assert asked and not any(TwoSites.other in path for path in asked)
    assert (await world.connection(tenant)).source_access_policy == "enforced"


# --- connections from before the readers were read ------------------------------------------------


_OLD = (
    "read:confluence-content.all",
    "read:confluence-space.summary",
    "read:confluence-content.summary",
    "read:confluence-user",
    "search:confluence",
    "readonly:content.attachment:confluence",
    "offline_access",
)


class OldSignIn(Confluence):
    """Signed in with the scopes of before; every other call is refused."""

    requested_scopes: ClassVar[list[str]] = list(_OLD)
    sign_in = replace(Confluence.sign_in, scopes=_OLD, answer=lambda: {"scope": " ".join(_OLD)})

    def check_call(self, call: Call) -> None:
        super().check_call(call)
        assert "/api/v2/" not in call.path and "/group" not in call.path
        assert "restrictions" not in call.query.get("expand", "")


async def _as_before(world: World, tenant: Tenant, change: Callable[[dict[str, Any]], Any]) -> None:
    async with world.sessions() as session, session.begin():
        connection = await session.get_one(ConnectorConnection, tenant.connection_id)
        connection.source_access_policy = "record_only"
        jobs = select(ConnectorSyncJob).where(
            ConnectorSyncJob.connection_id == tenant.connection_id
        )
        for job in await session.scalars(jobs):
            job.cursor_json = change(dict(job.cursor_json or {}))


async def _choose(world: World, tenant: Tenant, spaces: list[str]) -> None:
    async with world.sessions() as session, session.begin():
        await world.setup.change(
            session,
            organization_id=tenant.org_id,
            connection_id=tenant.connection_id,
            user_id=tenant.user_id,
            settings={"space_keys": spaces},
        )


def _closed(service: Confluence) -> None:
    for item_id, want in service.expected.items():
        service.expected[item_id] = Expect(want.title, UNKNOWN, want.text, want.content)


async def test_an_older_connection_goes_on_without_a_new_sign_in(world: World) -> None:
    service = OldSignIn("alpha")
    service.settings["space_keys"] = ["DOC"]
    _closed(service)
    tenant = await world.connect(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    await _as_before(world, tenant, lambda cursor: {"since": cursor["since"]})
    service.new()
    service.edit()
    _closed(service)
    await world.sync_ok(tenant)
    await world.check(tenant)
    assert (await world.connection(tenant)).source_access_policy == "record_only"


async def test_an_older_connection_signs_in_again(world: World) -> None:
    """Then one full pass reads all readers, and no unchanged document again."""
    service = Confluence("alpha")
    service.settings["space_keys"] = ["DOC"]
    tenant = await _connect(world, service)
    await _as_before(
        world,
        tenant,
        lambda cursor: {"since": cursor["since"], "scope": cursor["scope"].split(" + readers")[0]},
    )
    tenant.adapter.downloads.clear()
    service.limits[service.travel] = (set(), {"g-lead"})
    service.update_readers()
    await world.sync_ok(tenant)
    await world.sync_ok(tenant)
    await world.check(tenant)
    # A page without text has no document, so every pass asks for it.
    [empty] = [i for i, want in service.expected.items() if want.title == "Empty"]
    assert set(tenant.adapter.downloads) <= {empty}
    assert (await world.connection(tenant)).source_access_policy == "record_only"
    assert await _readers(world, tenant, service.travel) == {service.person("vera")}


async def test_an_older_connection_without_a_choice_reads_every_space(world: World) -> None:
    service = Confluence("alpha")
    tenant = await world.connect(service)
    await world.make_older(tenant)
    await _choose(world, tenant, [])
    await world.sync_ok(tenant)
    held = await world.held(tenant)
    marked = {item_id for item_id in service.expected if not item_id.startswith("comment-")}
    assert marked <= set(held)


async def test_scopes_are_all_or_nothing() -> None:
    assert set(Confluence.sign_in.scopes) >= ACCESS_SCOPES
    assert not set(_OLD) >= ACCESS_SCOPES
