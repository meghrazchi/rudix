"""Google Drive: who may read a file, as far as Google tells (C-access rules, one by one)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.google_drive.access import item_access, split_group_id
from app.domains.connectors.providers.google_drive.client import DriveClient
from app.domains.connectors.providers.google_drive.directory import (
    GROUP_SCOPE,
    USER_SCOPE,
)
from app.domains.connectors.providers.google_drive.readers import Readers, rule_of
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from tests.test_google_drive_changes import _FILES, _serve

_DIRECTORY = "/admin/directory/v1"
_OPEN = {"driveMembersOnly": False, "domainUsersOnly": False}


def _user(name: str = "ann", role: str = "reader", **more: Any) -> dict[str, Any]:
    email = f"{name}@demo.example.test"
    return {"id": f"id-{name}", "type": "user", "role": role, "emailAddress": email, **more}


def _group(email: str = "team@demo.example.test", **more: Any) -> dict[str, Any]:
    return {"id": "g", "type": "group", "role": "reader", "emailAddress": email, **more}


def _anyone(**more: Any) -> dict[str, Any]:
    return {"id": "a", "type": "anyone", "role": "reader", **more}


def _domain(name: str = "demo.example.test", **more: Any) -> dict[str, Any]:
    return {"id": "d", "type": "domain", "role": "reader", "domain": name, **more}


def _detail(kind: str = "file", *, inherited: bool = False) -> dict[str, Any]:
    return {"permissionType": kind, "role": "reader", "inherited": inherited}


def _names(access: ItemAccess) -> set[str]:
    assert access.mode == "restricted"
    return {reader.provider_id for reader in access.readers}


@pytest.mark.parametrize("rows", [None, []])
def test_permissions_that_are_not_shown_are_unknown(rows: Any) -> None:
    assert item_access(rows).mode == "unknown"


@pytest.mark.parametrize(
    "role", ["owner", "organizer", "fileOrganizer", "writer", "commenter", "reader"]
)
def test_every_role_that_can_read(role: str) -> None:
    [reader] = item_access([_user(role=role)]).readers
    assert (reader.provider_id, reader.email) == ("ann@demo.example.test", "ann@demo.example.test")


@pytest.mark.parametrize(
    "row",
    [
        "not an object",
        _user(role="somethingNew"),
        _user(deleted=True),
        _user(view="published"),
        _user(view="metadata"),
        _user(expirationTime="2030-01-01T00:00:00Z"),
        _user(id=""),
        _user(id="1" * 256),
        _group(email="no address"),
        _group(email=""),
        _anyone(),
        _anyone(allowFileDiscovery=False),
        _domain(),
        _domain(allowFileDiscovery=False),
        _domain("no domain", allowFileDiscovery=True),
        {"id": "x", "type": "somethingNew", "role": "reader"},
        _user(inheritedPermissionsDisabled=True, permissionDetails=[_detail(inherited=True)]),
        _user(inheritedPermissionsDisabled=True, permissionDetails=[{"role": "reader"}]),
        # Without the details nothing says that the person was added to the folder itself.
        _user(inheritedPermissionsDisabled=True),
        _user(emailAddress=f"{'a' * 180}@{'b' * 100}.example.test"),
    ],
)
def test_what_gives_nobody_access(row: Any) -> None:
    assert _names(item_access([row, _user("owner", "owner")])) == {"owner@demo.example.test"}
    assert _names(item_access([row])) == set()


@pytest.mark.parametrize(
    "row",
    [
        _user(inheritedPermissionsDisabled=True, permissionDetails=[_detail()]),
        _user(role="organizer", inheritedPermissionsDisabled=True, permissionDetails="?"),
        _user(
            role="owner",
            inheritedPermissionsDisabled=True,
            permissionDetails=[_detail(inherited=True)],
        ),
    ],
)
def test_who_stays_in_a_folder_with_limited_access(row: Any) -> None:
    assert _names(item_access([row])) == {"ann@demo.example.test"}


def test_groups_domains_and_the_open_web() -> None:
    rows = [_group(" Team@Demo.example.test "), _domain(allowFileDiscovery=True)]
    assert _names(item_access(rows)) == {"team@demo.example.test", "domain:demo.example.test"}
    assert item_access([_anyone(allowFileDiscovery=True)]).mode == "public_in_source"


def test_a_drive_for_members_only() -> None:
    rows = [
        _user(permissionDetails=[_detail()]),
        _user("bob", permissionDetails=[_detail("member", inherited=True)]),
        _anyone(allowFileDiscovery=True, permissionDetails=[_detail()]),
    ]
    assert _names(item_access(rows, members_only=True)) == {"bob@demo.example.test"}


def test_a_drive_for_one_domain_only() -> None:
    outside = _user("eve", emailAddress="eve@other.example.test")
    rows = [
        _user(),
        outside,
        _user("nobody", emailAddress=None),
        _group("team@other.example.test"),
        _group("x" * 180 + "@" + "y" * 60 + ".test"),
        _domain(allowFileDiscovery=True),
        _domain("other.example.test", allowFileDiscovery=True),
        _anyone(allowFileDiscovery=True),
    ]
    assert _names(item_access(rows, domain="demo.example.test")) == {
        "ann@demo.example.test",
        "demo.example.test|team@other.example.test",
        "domain:demo.example.test",
    }


def test_group_ids() -> None:
    assert split_group_id("t@a.test") == ("t@a.test", None, False)
    assert split_group_id("a.test|t@b.test") == ("t@b.test", "a.test", False)
    assert split_group_id("domain:a.test") == ("a.test", None, True)


@pytest.mark.parametrize(
    ("restrictions", "rule"),
    [
        (_OPEN, ""),
        ({**_OPEN, "driveMembersOnly": True}, "members"),
        ({"driveMembersOnly": False}, "domain"),
        ({}, "members,domain"),
        (None, "members,domain"),
    ],
)
def test_restrictions_that_are_missing_count(restrictions: Any, rule: str) -> None:
    assert rule_of({"id": "d", "restrictions": restrictions}) == rule


def _in_drive(file_id: str = "f", **more: Any) -> dict[str, Any]:
    return {"id": file_id, "driveId": "d", "parents": ["p"], "mimeType": "text/plain", **more}


def _answers(restrictions: Any = _OPEN, address: Any = "me@demo.example.test") -> dict[str, Any]:
    return {
        "/drive/v3/drives/d": {"id": "d", "restrictions": restrictions},
        "/drive/v3/about": {"user": {"emailAddress": address}},
        f"{_FILES}/f/permissions": {"permissions": [_user("own")]},
        f"{_FILES}/p/permissions": {"permissions": [_user("folder")]},
    }


@pytest.mark.asyncio
async def test_a_file_without_own_permissions_has_those_of_its_folder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _, seen = _serve(monkeypatch, _answers())
    readers = Readers(DriveClient("tok", timeout=1))
    inherits = [_in_drive(f"f{i}", hasAugmentedPermissions=False) for i in range(3)]
    for file in inherits:
        assert _names(await readers.of(file)) == {"folder@demo.example.test"}
    # The drive and the folder are asked for once.
    assert len(seen) == 2
    assert _names(await readers.of(_in_drive(hasAugmentedPermissions=True))) == {
        "own@demo.example.test"
    }
    assert _names(await readers.of(_in_drive())) == {"own@demo.example.test"}
    folder = _in_drive(hasAugmentedPermissions=False, mimeType="application/vnd.google-apps.folder")
    assert _names(await readers.of(folder)) == {"own@demo.example.test"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "lost",
    [
        "/drive/v3/drives/d",
        f"{_FILES}/f/permissions",
    ],
)
async def test_what_cannot_be_read_closes_the_file(
    monkeypatch: pytest.MonkeyPatch, lost: str
) -> None:
    for answer in (httpx.Response(403, json={"error": {}}), httpx.Response(404), {}):
        _serve(monkeypatch, {**_answers(), lost: answer})
        readers = Readers(DriveClient("tok", timeout=1))
        assert (await readers.of(_in_drive())).mode == "unknown"


@pytest.mark.asyncio
async def test_a_drive_for_the_domain_of_the_account(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = _answers({**_OPEN, "domainUsersOnly": True})
    eve = _user("eve", emailAddress="eve@other.example.test")
    answers[f"{_FILES}/f/permissions"] = {"permissions": [_user(), eve]}
    _, seen = _serve(monkeypatch, answers)
    readers = Readers(DriveClient("tok", timeout=1), {"d": "domain"})
    assert _names(await readers.of(_in_drive())) == {"ann@demo.example.test"}
    assert _names(await readers.of(_in_drive())) == {"ann@demo.example.test"}
    assert len(seen) == 2
    # Without the own address nobody can be told apart.
    for about in ({"user": {"emailAddress": None}}, {}):
        _serve(monkeypatch, {**answers, "/drive/v3/about": about})
        closed = Readers(DriveClient("tok", timeout=1), {"d": "domain"})
        assert (await closed.of(_in_drive())).mode == "unknown"


@pytest.mark.asyncio
async def test_an_outage_is_not_an_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, {**_answers(), f"{_FILES}/f/permissions": httpx.Response(503)})
    with pytest.raises(ConnectorProviderUnavailableError):
        await Readers(DriveClient("tok", timeout=1)).of(_in_drive())


@pytest.mark.asyncio
async def test_long_lists_of_permissions(monkeypatch: pytest.MonkeyPatch) -> None:
    def rows(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("pageToken", "0"))
        more = {"nextPageToken": str(page + 1)} if page + 1 < pages else {}
        return httpx.Response(200, json={"permissions": [_user(f"p{page}")], **more})

    _serve(monkeypatch, {**_answers(), f"{_FILES}/f/permissions": rows})
    pages = 3
    access = await Readers(DriveClient("tok", timeout=1)).of(_in_drive())
    assert _names(access) == {
        "p0@demo.example.test",
        "p1@demo.example.test",
        "p2@demo.example.test",
    }
    pages = 100
    access = await Readers(DriveClient("tok", timeout=1)).of(_in_drive())
    assert access.mode == "unknown", "a list that is cut off must not count as whole"


# -- people of groups and domains ----------------------------------------------------


def _member(name: str, **more: Any) -> dict[str, Any]:
    email = f"{name}@demo.example.test"
    return {"id": name, "email": email, "type": "USER", "status": "ACTIVE", **more}


async def _members(adapter: Any, ids: list[str], *scopes: str) -> dict[str, set[str]]:
    groups = await adapter.fetch_group_members(
        group_ids=ids, decrypted_credential={"access_token": "tok", "scopes": list(scopes)}
    )
    return {group.group_id: {person.email for person in group.members} for group in groups}


@pytest.mark.asyncio
async def test_members_of_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        _member("ann"),
        _member("other", email="other@far.example.test"),
        _member("nested", type="GROUP"),
        _member("gone", status="SUSPENDED"),
        _member("nameless", email=None),
        _member("stateless", status=None),
    ]
    team, far, lost, closed = (f"{n}@demo.example.test" for n in ("team", "far", "lost", "closed"))
    adapter, seen = _serve(
        monkeypatch,
        {
            f"{_DIRECTORY}/groups/{team}/members": {"members": rows},
            f"{_DIRECTORY}/groups/{far}/members": {"members": rows},
            f"{_DIRECTORY}/groups/{closed}/members": httpx.Response(403, json={"error": {}}),
        },
    )
    limited = f"demo.example.test|{far}"
    ids = [team, limited, lost, closed, "domain:demo.example.test"]
    assert await _members(adapter, ids) == {}
    assert seen == []
    found = await _members(adapter, ids, GROUP_SCOPE)
    ann = "ann@demo.example.test"
    assert found == {team: {ann, "other@far.example.test"}, limited: {ann}, lost: set()}
    assert seen[0].url.host == "admin.googleapis.com"
    assert seen[0].url.params["includeDerivedMembership"] == "true"


@pytest.mark.asyncio
async def test_people_of_a_domain(monkeypatch: pytest.MonkeyPatch) -> None:
    def users(request: httpx.Request) -> httpx.Response:
        active = {"suspended": False, "archived": False}
        first = [
            {"id": "1", "primaryEmail": "ann@demo.example.test", **active},
            {"id": "2", "primaryEmail": "bob@demo.example.test", "suspended": True},
            {"id": "3", "primaryEmail": "cid@demo.example.test"},
            {"id": "4", "primaryEmail": "?", **active},
        ]
        second = [{"id": "5", "primaryEmail": "dan@demo.example.test", **active}]
        if "pageToken" in request.url.params:
            return httpx.Response(200, json={"users": second})
        return httpx.Response(200, json={"users": first, "nextPageToken": "2"})

    adapter, _ = _serve(monkeypatch, {f"{_DIRECTORY}/users": users})
    name = "domain:demo.example.test"
    people = {"ann@demo.example.test", "dan@demo.example.test"}
    assert await _members(adapter, [name], USER_SCOPE) == {name: people}


@pytest.mark.asyncio
async def test_a_huge_group_does_not_hold_up_the_sync(monkeypatch: pytest.MonkeyPatch) -> None:
    def endless(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("pageToken", "0")) + 1
        return httpx.Response(200, json={"members": [], "nextPageToken": str(page)})

    huge, team = "huge@demo.example.test", "team@demo.example.test"
    adapter, seen = _serve(
        monkeypatch,
        {
            f"{_DIRECTORY}/groups/{huge}/members": endless,
            f"{_DIRECTORY}/groups/{team}/members": {"members": [_member("ann")]},
        },
    )
    found = await _members(adapter, [team, huge, team], GROUP_SCOPE)
    assert set(found) == {team}
    assert len(seen) == 200


@pytest.mark.asyncio
async def test_readers_are_asked_for_again_with_the_text(monkeypatch: pytest.MonkeyPatch) -> None:
    def file(request: httpx.Request) -> httpx.Response:
        if "alt" in request.url.params:
            return httpx.Response(200, content=b"text")
        return httpx.Response(200, json={"id": "f", "permissions": [_user()]})

    adapter, seen = _serve(monkeypatch, {f"{_FILES}/f": file})
    found = await adapter.download_file_content(
        provider_item_id="f",
        mime_type="text/plain",
        decrypted_credential={"access_token": "tok", "connection": str(uuid4())},
    )
    assert found is not None and _names(found.access) == {"ann@demo.example.test"}
    assert ["alt" in request.url.params for request in seen] == [True, False]
