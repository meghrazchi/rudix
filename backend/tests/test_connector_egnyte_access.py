"""Egnyte: who can read a folder, and how often people and groups are asked for."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.egnyte.access import (
    Directory,
    Person,
    folder_access,
    parse_person,
)
from app.domains.connectors.providers.egnyte.adapter import EgnyteConnectorAdapter
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

CREDENTIAL = {"access_token": "placeholder", "connection_scope": "org:1", "domain": "acme"}


def user(number: int, name: str, kind: str = "power", **more: Any) -> dict[str, Any]:
    return {
        "id": number,
        "userName": name,
        "email": f"{name}@acme.test",
        "active": True,
        "userType": kind,
        **more,
    }


PEOPLE = [
    user(1, "olga", "admin"),
    user(2, "Vera"),
    user(3, "stan", "standard"),
    user(4, "gone", active=False),
    user(5, "robot", isServiceAccount=True),
    user(6, "new", emailChangePending=True),
]
DIRECTORY = Directory(
    people=dict(found for row in PEOPLE if (found := parse_person(row))),
    groups={"sales": "g1", "twice": None},
    read_at=0,
    calls=2,
)


def allows(*rows: tuple[str, str], groups: tuple[tuple[str, str], ...] = ()) -> dict[str, Any]:
    return {
        "users": [{"subject": name, "permission": level} for name, level in rows],
        "groups": [{"subject": name, "permission": level} for name, level in groups],
    }


def ids(access: ItemAccess) -> set[str]:
    assert access.mode.value == "restricted"
    return {reader.provider_id for reader in access.readers}


def test_people_who_count() -> None:
    assert parse_person({"id": "1", "userName": "a"}) is None
    assert parse_person({"id": 1}) is None
    assert parse_person(user(9, "Ann")) == ("ann", Person("9", "Ann@acme.test", "power", True))
    for email in (None, "none", "a@" + "b" * 320):
        found = parse_person(user(9, "Ann", email=email))
        assert found and found[1].email is None
    assert DIRECTORY.people["new"].email is None
    assert not DIRECTORY.people["gone"].active and not DIRECTORY.people["robot"].active


@pytest.mark.parametrize("level", ["Viewer Only", "Viewer", "Editor", "Full", "Owner"])
def test_levels_that_read(level: str) -> None:
    access, lacking = folder_access(allows(("vera", level)), DIRECTORY)
    assert access == ItemAccess.restricted([AccessPrincipal.user("2", "vera@acme.test")])
    assert not lacking


@pytest.mark.parametrize("level", ["None", "Nav", "Something new", ""])
def test_levels_that_do_not_read(level: str) -> None:
    rows = allows(("vera", level), groups=(("Sales", level),))
    assert ids(folder_access(rows, DIRECTORY)[0]) == set()


@pytest.mark.parametrize(
    "answer",
    [
        *(None, [], "x", {}, {"users": [], "groups": []}, {"users": {"vera": "Full"}}),
        *({"groups": 5}, {"users": ["vera"]}, {"users": [{"permission": "Full"}]}),
    ],
)
def test_permissions_that_cannot_be_read_close_the_folder(answer: object) -> None:
    assert folder_access(answer, DIRECTORY) == (ItemAccess.unknown(), False)


def test_groups_are_sent_by_id_and_unknown_ones_open_nothing() -> None:
    rows = allows(groups=(("SALES", "Editor"), ("All Power Users", "Viewer")))
    access, lacking = folder_access(rows, DIRECTORY)
    assert ids(access) == {"group:g1", "default:power"} and not lacking
    for name in ("Twice", "Nobody knows"):
        access, lacking = folder_access(allows(groups=((name, "Full"),)), DIRECTORY)
        assert ids(access) == set() and lacking
    access, lacking = folder_access(allows(("stranger", "Full"), ("gone", "Full")), DIRECTORY)
    assert ids(access) == set() and lacking


def test_a_person_shut_out_does_not_come_in_through_a_group() -> None:
    rows = allows(("vera", "None"), ("stan", "Nav"), groups=(("Sales", "Full"), ("X", "None")))
    assert ids(folder_access(rows, DIRECTORY)[0]) == {"group:g1|without:2,3"}
    # Nobody knows who that is, so the group may not open it either.
    rows = allows(("stranger", "None"), groups=(("Sales", "Full"),))
    assert folder_access(rows, DIRECTORY) == (ItemAccess.unknown(), True)
    many = [user(10**9 + number, f"u{number}") for number in range(40)]
    crowd = Directory(dict(p for row in many if (p := parse_person(row))), {"sales": "g1"}, 0, 2)
    rows = allows(*((str(row["userName"]), "None") for row in many), groups=(("Sales", "Full"),))
    assert folder_access(rows, crowd)[0] == ItemAccess.unknown()


class Domain:
    """Users and groups, two per page, with the time the adapter sees."""

    def __init__(self) -> None:
        self.now = 0.0
        self.calls: list[str] = []
        self.users = list(PEOPLE)
        self.groups = [{"id": "g1", "displayName": "Sales"}, {"id": "g2", "displayName": "sales"}]
        self.groups += [{"id": "g3", "displayName": "Ops"}, {"displayName": "no id"}]
        self.members: dict[str, Any] = {
            "g3": {"members": [{"value": 1}, {"value": 2}, {"value": 4}, "odd"]}
        }
        self.replace: dict[str, httpx.Response] = {}
        self.adapter = EgnyteConnectorAdapter(httpx.MockTransport(self.answer), lambda: self.now)

    def answer(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path in self.replace:
            return self.replace[path]
        name = path.rpartition("/")[2]
        if name in ("users", "groups"):
            rows = getattr(self, name)
            start = int(request.url.params["startIndex"]) - 1
            return httpx.Response(
                200, json={"totalResults": len(rows), "resources": rows[start : start + 2]}
            )
        found = self.members.get(name)
        return httpx.Response(200, json=found) if found is not None else httpx.Response(404)

    async def read(self, *groups: str, scope: str = "org:1") -> dict[str, set[str]]:
        found = await self.adapter.fetch_group_members(
            group_ids=groups, decrypted_credential={**CREDENTIAL, "connection_scope": scope}
        )
        return {group.group_id: {m.provider_id for m in group.members} for group in found}


async def test_members_of_groups() -> None:
    domain = Domain()
    assert await domain.read() == {} and domain.calls == []
    assert await domain.read(
        "group:g3", "group:g3|without:2", "group:gone", "default:admins", "default:power",
        "default:standard", "default:standard-power", "default:standard-power|without:3", "odd",
    ) == {
        "group:g3": {"1", "2"},
        "group:g3|without:2": {"1"},
        "group:gone": set(),
        "default:admins": {"1"},
        "default:power": {"2", "6"},
        "default:standard": {"3"},
        "default:standard-power": {"2", "3", "6"},
        "default:standard-power|without:3": {"2", "6"},
    }  # fmt: skip
    assert domain.calls.count("/pubapi/v2/groups/g3") == 1


async def test_people_are_asked_for_rarely_and_per_connection() -> None:
    domain = Domain()
    await domain.read("group:g3")
    first = len(domain.calls)
    assert first == 3 + 2 + 1
    domain.members["g3"] = {"members": []}
    domain.now = first * 360 - 1
    assert await domain.read("group:g3") == {"group:g3": {"1", "2"}}
    assert len(domain.calls) == first
    # Another customer never gets what was read for the first.
    assert await domain.read("group:g3", scope="org:2") == {"group:g3": set()}
    domain.now = first * 360
    assert await domain.read("group:g3") == {"group:g3": set()}


async def test_a_group_that_cannot_be_read_keeps_its_members() -> None:
    domain = Domain()
    path = "/pubapi/v2/groups/g3"
    domain.members["g3"] = {"displayName": "Ops"}
    assert await domain.read("group:g3", "default:admins") == {"default:admins": {"1"}}
    domain.replace[path] = httpx.Response(403)
    assert await domain.read("group:g3", "default:admins") == {"default:admins": {"1"}}
    domain.replace[path] = httpx.Response(429, headers={"Retry-After": "900"})
    assert await domain.read("default:admins", "group:g3") == {"default:admins": {"1"}}
    with pytest.raises(ConnectorRateLimitError):
        await domain.read("group:g3", "default:admins")


@pytest.mark.parametrize(
    "answer",
    [
        {"resources": []},
        {"totalResults": 5, "resources": {}, "x": 1},
        {"totalResults": 5, "resources": "no"},
        {"totalResults": 5},
    ],
)
async def test_an_incomplete_list_of_people_is_an_error(answer: dict[str, Any]) -> None:
    domain = Domain()
    domain.replace["/pubapi/v2/users"] = httpx.Response(200, json=answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await domain.read("default:admins")


async def test_a_list_of_people_without_end_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.egnyte.people._MAX_PAGES", 3)
    domain = Domain()
    domain.replace["/pubapi/v2/users"] = httpx.Response(
        200, json={"totalResults": 10**6, "resources": [user(1, "olga")]}
    )
    with pytest.raises(ConnectorProviderUnavailableError, match="did not finish"):
        await domain.read("default:admins")
    assert len(domain.calls) == 3


async def test_an_account_that_is_no_administrator_is_told() -> None:
    domain = Domain()
    domain.replace["/pubapi/v2/users"] = httpx.Response(403)
    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await domain.adapter.discover_sources(decrypted_credential=CREDENTIAL)
