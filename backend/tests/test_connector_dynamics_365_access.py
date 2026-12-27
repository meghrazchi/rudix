"""Dynamics 365 connector: requests, errors, tokens, and who may read."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.dynamics_365 import client as client_module
from app.domains.connectors.providers.dynamics_365.access import GroupReference
from app.domains.connectors.providers.dynamics_365.directory import (
    BASIC,
    DEEP,
    GLOBAL,
    LOCAL,
    Directory,
    Role,
    trusted_email,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_simulation.wire import Call
from tests.test_connector_dynamics_365_support import Environment, on, rows


@pytest.fixture
def env() -> Environment:
    return Environment()


def answer(status: int = 200, **more: Any) -> Callable[[], httpx.Response]:
    return lambda: httpx.Response(status, **more)


# -- requests --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (
            answer(400, json={"error": {"message": "private text"}}),
            ConnectorProviderUnavailableError,
        ),
        (answer(401), ConnectorAuthError),
        (answer(403, json={"error": {"message": "private text"}}), ConnectorPermissionError),
        (answer(404), ConnectorContentError),
        (answer(429, headers={"retry-after": "7"}), ConnectorRateLimitError),
        (
            answer(302, headers={"location": "https://evil.test/"}),
            ConnectorProviderUnavailableError,
        ),
        (answer(503), ConnectorProviderUnavailableError),
        (answer(content=b"<html>"), ConnectorProviderUnavailableError),
        (answer(json=[]), ConnectorProviderUnavailableError),
        (answer(json={"value": "no"}), ConnectorProviderUnavailableError),
        (answer(json={"value": [1]}), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(
    env: Environment, reply: Callable[[], httpx.Response], error: type[Exception]
) -> None:
    env.replies = [on("/roles", reply)]
    with pytest.raises(error) as caught:
        await env.full()
    assert "private" not in str(caught.value)
    assert "evil.test" not in {call.host for call in env.calls}


async def test_a_broken_connection(env: Environment) -> None:
    def drop() -> httpx.Response:
        raise httpx.ConnectError("no route to alpha")

    env.replies = [on("/roles", drop)]
    with pytest.raises(ConnectorProviderUnavailableError) as caught:
        await env.full()
    assert "alpha" not in str(caught.value)


@pytest.mark.parametrize(
    "link",
    [
        "https://evil.test/api/data/v9.2/knowledgearticles?$skiptoken=1",
        "http://alpha.crm4.dynamics.com/api/data/v9.2/knowledgearticles?$skiptoken=1",
        "https://alpha.crm4.dynamics.com:8443/api/data/v9.2/knowledgearticles?$skiptoken=1",
        "https://u@alpha.crm4.dynamics.com/api/data/v9.2/knowledgearticles?$skiptoken=1",
        "https://alpha.crm4.dynamics.com/api/data/v9.2/contacts?$skiptoken=1",
        "https://alpha.crm4.dynamics.com/api/data/v9.2/knowledgearticles",
        "https://alpha.crm4.dynamics.com:x/api/data/v9.2/knowledgearticles?a=1",
        5,
    ],
)
async def test_links_to_other_places_are_refused(env: Environment, link: Any) -> None:
    env.replies = [on("/knowledgearticles", rows(nextLink=link))]
    with pytest.raises(ConnectorProviderUnavailableError, match="another address"):
        await env.full()
    assert {call.host for call in env.calls} <= env.service.api_hosts


async def test_a_list_that_is_too_long(env: Environment, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_PAGES", 2)
    link = "https://alpha.crm4.dynamics.com/api/data/v9.2/roles?$skiptoken=1"
    env.replies = [on("/roles", rows(nextLink=link))]
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await env.members()


# -- token -------------------------------------------------------------------------------------------


def tokens(env: Environment) -> int:
    return sum(call.path.endswith("/token") for call in env.calls)


async def test_one_token_for_many_calls_and_a_new_one_when_it_ends(env: Environment) -> None:
    await env.full()
    assert tokens(env) == 1
    env.service.auth.access = "ended"
    await env.full()
    assert tokens(env) == 2
    secret = env.service.auth.client_secret
    for call in env.calls:
        if not call.path.endswith("/token"):
            assert secret not in call.everything()


async def test_a_fresh_token_that_is_refused_is_not_tried_again(env: Environment) -> None:
    env.replies = [on("/businessunits", answer(401))]
    with pytest.raises(ConnectorAuthError):
        await env.full()
    assert tokens(env) == 1


async def test_a_new_secret_gets_a_new_token(env: Environment) -> None:
    await env.members()
    env.service.auth.renew()
    await env.members()
    assert tokens(env) == 1  # the people are still known
    await env.full()
    assert tokens(env) == 2


async def test_a_short_token_is_not_kept(env: Environment) -> None:
    good = {"access_token": "access-alpha-0-end", "expires_in": 60}
    env.service.auth.access = "access-alpha-0-end"
    env.replies = [on("/token", answer(json=good))]
    await env.adapter.list_items(**env.common({}))
    assert tokens(env) > 5


@pytest.mark.parametrize(
    ("reply", "error"),
    [
        (answer(400, json={"error_description": "AADSTS90002 private"}), ConnectorAuthError),
        (answer(401), ConnectorAuthError),
        (answer(429), ConnectorRateLimitError),
        (answer(500), ConnectorProviderUnavailableError),
        (answer(json={}), ConnectorProviderUnavailableError),
    ],
)
async def test_token_errors(
    env: Environment, reply: Callable[[], httpx.Response], error: type[Exception]
) -> None:
    env.replies = [on("/token", reply)]
    with pytest.raises(error) as caught:
        await env.full()
    assert "private" not in str(caught.value)


# -- tables ------------------------------------------------------------------------------------------


async def test_a_table_the_environment_does_not_have(env: Environment) -> None:
    env.replies = [on("'opportunity')", answer(404))]
    with pytest.raises(ConnectorPermissionError, match="Opportunity"):
        await env.full()


@pytest.mark.parametrize(
    "change",
    [
        {"Attributes": None},
        {"Privileges": None},
        {"Privileges": []},
        {"OwnershipType": "OrganizationOwned"},
    ],
)
async def test_an_unexpected_table_is_not_read(env: Environment, change: dict[str, Any]) -> None:
    def changed(call: Call) -> httpx.Response | None:
        if "'incident'" not in call.path:
            return None
        return httpx.Response(200, json=env.service.answer(call).json() | change)

    env.replies = [changed]
    with pytest.raises(ConnectorProviderUnavailableError):
        await env.full()


# -- people ------------------------------------------------------------------------------------------


async def test_members_of_the_groups_of_records(env: Environment) -> None:
    service = env.service
    items, _ = await env.full()
    for name, want in service.expected.items():
        access = items[name].access
        assert access is not None
        members = await env.members(*(reader.provider_id for reader in access.readers))
        people = {
            service.person(service.names[user]) for group in members.values() for user in group
        }
        assert people == want.readers, want.title


async def test_people_are_read_once_for_many_groups(env: Environment) -> None:
    await env.members("a")
    before = len(env.calls)
    assert await env.members("b") == {"b": set()}
    assert len(env.calls) == before


async def test_groups_made_under_other_rules_are_empty(env: Environment) -> None:
    items, _ = await env.full()
    access = items[env.service.first].access
    assert access is not None
    noted = next(r.provider_id for r in access.readers if r.provider_id.endswith(":org"))
    assert (await env.members(noted))[noted] == {env.service.vera}
    kind, _, _, scope = noted.split(":")
    changed = f"{kind}:{'0' * 16}:n:{scope}"
    strange = f"{noted}:x"
    assert await env.members(changed, strange) == {changed: set(), strange: set()}
    env.forget()
    env.settings["include_notes"] = False
    assert await env.members(noted) == {noted: set()}
    env.forget()
    env.settings["record_types"] = ["knowledge"]
    assert await env.members(noted) == {noted: set()}


async def test_a_noted_group_without_the_notes_table_is_empty() -> None:
    env = Environment(record_types=["knowledge"])
    items, _ = await env.full()
    access = items[env.service.open_article].access
    assert access is not None
    group = next(r.provider_id for r in access.readers if r.provider_id.endswith(":org"))
    noted = group.replace(":-:", ":n:")
    assert await env.members(group, noted) == {group: {env.service.vera}, noted: set()}


USER = {
    "isdisabled": False,
    "islicensed": True,
    "accessmode": 0,
    "applicationid": None,
}


@pytest.mark.parametrize(
    "change",
    [
        {"isdisabled": True},
        {"isdisabled": None},
        {"islicensed": False},
        {"islicensed": None},
        {"accessmode": 1},
        {"accessmode": 4},
        {"applicationid": "33333333-3333-3333-3333-333333333333"},
        {"_businessunitid_value": "33333333-3333-3333-3333-333333333333"},
        {"_businessunitid_value": None},
    ],
)
async def test_only_working_people_read(env: Environment, change: dict[str, Any]) -> None:
    items, _ = await env.full()
    access = items[env.service.open_article].access
    assert access is not None
    groups = [reader.provider_id for reader in access.readers]
    vera = env.service.vera
    user = {
        **USER,
        "systemuserid": vera,
        "_businessunitid_value": env.service.root,
        "domainname": "vera@alpha.example.test",
        "systemuserroles_association": [{"roleid": env.service.all_role}],
    }
    env.replies = [on("/systemusers", rows(user))]
    assert vera in set().union(*(await env.members(*groups)).values())
    env.forget()
    env.replies = [on("/systemusers", rows(user | change))]
    assert not set().union(*(await env.members(*groups)).values())


async def test_a_disabled_business_unit_and_odd_privileges(env: Environment) -> None:
    items, _ = await env.full()
    access = items[env.service.open_article].access
    assert access is not None
    groups = [reader.provider_id for reader in access.readers]
    units = [
        {"businessunitid": env.service.root, "isdisabled": False},
        {"businessunitid": env.service.west, "isdisabled": True},
    ]
    env.replies = [on("/businessunits", rows(*units))]
    assert not set().union(*(await env.members(*groups)).values())
    privilege = {
        "roleid": env.service.all_role,
        "privilegeid": env.service.guid(50),
        "privilegedepthmask": GLOBAL,
        "recordfilterid": None,
    }
    for change, found in (
        ({}, {env.service.vera}),
        ({"privilegedepthmask": 16}, set()),
        ({"privilegedepthmask": None}, set()),
        ({"recordfilterid": env.service.guid(77)}, set()),
    ):
        env.forget()
        env.replies = [on("/roleprivilegescollection", rows(privilege | change))]
        assert set().union(*(await env.members(*groups)).values()) == found
    env.forget()
    del privilege["recordfilterid"]
    env.replies = [on("/roleprivilegescollection", rows(privilege))]
    assert not set().union(*(await env.members(*groups)).values())


async def test_missing_role_lists_fail_the_call(env: Environment) -> None:
    team = {"teamid": env.service.team, "teamroles_association": []}
    env.replies = [on("/teams", rows(team))]
    with pytest.raises(ConnectorProviderUnavailableError, match="members"):
        await env.members("a")


def directory(depth: int, *, for_members: bool = False, copy: bool = False) -> Directory:
    """Units top > mid > low, with a circle; ann has the role herself, tom through a team."""
    role = Role("mid", "root" if copy else "role", for_members)
    return Directory(
        people={"ann": None, "tom": None, "eve": None},
        user_roles={"ann": {"role"}, "tom": set(), "eve": {"unknown"}},
        team_roles={"team": {"role"}, "idle": set()},
        team_members={"team": {"tom"}, "idle": {"eve"}},
        roles={"role": role},
        children={"top": {"mid"}, "mid": {"low"}, "low": {"mid"}},
        depths={("root" if copy else "role", "read"): depth},
    )


@pytest.mark.parametrize("copy", [False, True])
def test_depths(copy: bool) -> None:
    both = {"ann", "tom"}
    found = {
        depth: directory(depth, copy=copy).readers("read") for depth in (BASIC, LOCAL, DEEP, GLOBAL)
    }
    assert [found[depth].everywhere for depth in found] == [set(), set(), set(), both]
    assert [found[depth].by_unit for depth in found] == [
        {},
        {"mid": both},
        {"mid": both, "low": both},
        {},
    ]
    assert all(readers.own == {"ann"} for readers in found.values())
    assert all(readers.by_team == {"team": {"tom"}} for readers in found.values())
    assert directory(BASIC, for_members=True).readers("read").own == both
    nothing = directory(GLOBAL).readers("write")
    assert not nothing.everywhere and not nothing.own and not nothing.by_team


def test_group_ids() -> None:
    guid = "00000000-0000-4000-8000-000000000001"
    parsed = GroupReference.parse(f"case:{'a' * 16}:n:owner:{guid}")
    assert parsed == GroupReference("case", "a" * 16, True, "owner", guid)
    assert GroupReference.parse(f"case:{'a' * 16}:-:org") is not None
    for wrong in ("", "case", f"case:{'a' * 16}:-:org:{guid}", f"note:{'a' * 16}:-:org"):
        assert GroupReference.parse(wrong) is None


@pytest.mark.parametrize(
    ("name", "email", "trust", "found"),
    [
        ("Ann@Acme.test", "ann@acme.test", False, "ann@acme.test"),
        ("ann@acme.test", "other@acme.test", False, None),
        ("ann@acme.test", "other@acme.test", True, "other@acme.test"),
        ("guest_x.test#EXT#@acme.test", "guest@x.test", True, None),
        ("ann", "ann", False, None),
        (None, None, True, None),
    ],
)
def test_emails(name: str | None, email: str | None, trust: bool, found: str | None) -> None:
    row = {"domainname": name, "internalemailaddress": email}
    assert trusted_email(row, trust_all=trust) == found
