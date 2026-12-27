"""Who can read an item: shared folders, file members, groups, team accounts."""

from __future__ import annotations

import json

import httpx
import pytest

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode
from tests.test_connector_dropbox_fake import (
    CONNECTION,
    ME,
    ORG,
    FakeDropbox,
    credential,
    delta,
    error,
    file,
    folder,
    full_pass,
    group,
    in_share,
    member,
    upserted,
)

pytestmark = pytest.mark.asyncio

MINE = ItemAccess.restricted([AccessPrincipal.user(ME, "me@example.com")])


def ids(access: ItemAccess | None) -> list[str]:
    assert access is not None and access.mode is ItemAccessMode.restricted
    return [reader.provider_id for reader in access.readers]


def shared() -> FakeDropbox:
    fake = FakeDropbox()
    fake.shared = ["s1"]
    fake.listings["/docs"] = [
        folder("/Docs/Team", "id:team", sharing_info={"shared_folder_id": "s1"}),
        file("/Docs/Team/a.pdf", "id:a", **in_share("s1")),
        file("/Docs/Team/b.pdf", "id:b", **in_share("s1")),
        file("/Docs/private.pdf", "id:p"),
    ]
    fake.folder_members["s1"] = {
        "users": [
            member(ME, "owner"),
            member("dbid:ann"),
            member("dbid:unverified"),
            member("dbid:gone"),
            member("dbid:passing", "traverse"),
            {"access_type": None, "user": {"account_id": "dbid:odd"}},
        ],
        "groups": [group("g:1"), {**group("g:no"), "access_type": {".tag": "no_access"}}],
        "invitees": [{"access_type": {".tag": "editor"}, "invitee": {"email": "x@example.com"}}],
    }
    fake.accounts = {
        "dbid:unverified": {"email_verified": False},
        "dbid:gone": {"disabled": True},
    }
    return fake


async def test_shared_folder_members_are_read_once_and_verified() -> None:
    fake = shared()
    items, _ = await full_pass(fake.adapter(), credential())
    by_id = {i.provider_item_id: i for i in items}

    access = by_id["id:a"].access
    assert ids(access) == ["g:1", "dbid:ann", ME, "dbid:unverified"]
    assert access is not None
    emails = {r.provider_id: r.email for r in access.readers}
    assert emails["dbid:ann"] == "ann@example.com" and emails["dbid:unverified"] is None
    assert by_id["id:team"].access == access == by_id["id:b"].access
    assert by_id["id:p"].access == MINE
    assert by_id["id:a"].acl_hash == access.digest()
    assert fake.routes().count("sharing/list_folder_members") == 1


async def test_member_pages_are_followed_and_a_repeat_is_unknown() -> None:
    fake = shared()
    fake.folder_members["s1"] = {"users": [member("dbid:ann")], "cursor": "m1"}
    fake.overrides["sharing/list_folder_members/continue"] = httpx.Response(
        200, json={"users": [member("dbid:bob")]}
    )
    items, _ = await full_pass(fake.adapter(), credential())
    assert ids(items[1].access) == ["dbid:ann", "dbid:bob"]

    fake.overrides["sharing/list_folder_members/continue"] = httpx.Response(
        200, json={"users": [], "cursor": "m1"}
    )
    items, _ = await full_pass(fake.adapter(), credential())
    assert items[1].access == ItemAccess.unknown()


async def test_unreadable_members_are_unknown_never_public() -> None:
    fake = shared()
    fake.folder_members = {}
    fake.listings["/docs"] += [
        folder("/Docs/T", "id:t", sharing_info={"traverse_only": True}),
        file("/Docs/own.pdf", "id:o", has_explicit_shared_members=True),
    ]
    items, _ = await full_pass(fake.adapter(), credential())
    modes = {i.provider_item_id: i.access.mode for i in items if i.access}

    assert modes["id:a"] == modes["id:t"] == modes["id:o"] == ItemAccessMode.unknown
    assert modes["id:p"] == ItemAccessMode.restricted
    assert ItemAccessMode.public_in_source not in modes.values()


async def test_failed_verification_keeps_ids_without_addresses() -> None:
    fake = shared()
    fake.overrides["users/get_account_batch"] = error("no_account/")
    items, _ = await full_pass(fake.adapter(), credential())
    access = items[1].access
    assert access is not None and all(r.email is None for r in access.readers)


async def test_file_members_are_added_and_their_removal_is_noticed() -> None:
    fake = shared()
    fake.listings["/docs"] = [file("/Docs/f.pdf", "id:f", has_explicit_shared_members=True)]
    fake.file_members["id:f"] = {"users": [member("dbid:guest")]}
    adapter = fake.adapter()
    items, cursor = await full_pass(adapter, credential())
    assert ids(items[0].access) == ["dbid:guest", ME]
    sent = next(r for r in fake.requests if r.url.path.endswith("list_file_members"))
    assert json.loads(sent.content)["include_inherited"] is False

    changes, cursor = await delta(adapter, credential(), cursor)
    assert changes == []

    fake.file_members["id:f"] = {"users": []}
    changes, _ = await delta(adapter, credential(), cursor)
    assert changes[0].item is not None and ids(changes[0].item.access) == [ME]


async def test_removed_folder_member_reaches_the_next_delta() -> None:
    fake = shared()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())

    fake.folder_members["s1"] = {"users": [member(ME, "owner")]}
    changes, cursor = await delta(adapter, credential(), cursor)

    again = next(c.item for c in changes if c.provider_item_id == "id:a")
    assert again is not None and ids(again.access) == [ME]
    changes, _ = await delta(adapter, credential(), cursor)
    assert changes == []


async def test_a_new_shared_folder_reads_everything_again() -> None:
    fake = shared()
    adapter = fake.adapter()
    _, cursor = await full_pass(adapter, credential())

    fake.shared = ["s1", "s2"]
    changes, _ = await delta(adapter, credential(), cursor)
    assert upserted(changes) == ["id:a", "id:b", "id:p", "id:team"]


async def test_two_connections_with_the_same_token_share_no_readers() -> None:
    fake = shared()
    adapter = fake.adapter()
    ours = credential(connection_scope="org-a:1")
    theirs = credential(connection_scope="org-b:2")
    arguments = {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "page_size": 100,
    }
    fake.listings["/docs"] = {
        "entries": [file("/Docs/a.pdf", "id:a", **in_share("s1"))],
        "cursor": "more",
        "has_more": True,
    }
    first = await adapter.list_items(decrypted_credential=ours, cursor={}, **arguments)
    fake.folder_members["s1"] = {"users": [member("dbid:other")]}
    fake.pages["more"] = [file("/Docs/b.pdf", "id:b", **in_share("s1"))]

    # The very same cursor, and so the same run marker.
    cursor = first.next_cursor or {}
    other = await adapter.list_items(decrypted_credential=theirs, cursor=cursor, **arguments)
    again = await adapter.list_items(decrypted_credential=ours, cursor=cursor, **arguments)

    assert ids(other.items[0].access) == ["dbid:other"]
    assert ids(again.items[0].access) == ids(first.items[0].access) != ["dbid:other"]


async def test_team_space_uses_the_path_root_header() -> None:
    fake = shared()
    fake.root_info = {".tag": "team", "root_namespace_id": "7"}
    adapter = fake.adapter()

    def listed() -> httpx.Request:
        return [r for r in fake.requests if "list_folder" in r.url.path][-1]

    await full_pass(adapter, credential())
    assert "Dropbox-API-Path-Root" not in listed().headers

    _, cursor = await full_pass(adapter, credential(include_team_spaces=True))
    header = json.loads(listed().headers["Dropbox-API-Path-Root"])
    assert header == {".tag": "root", "root": "7"}

    fake.root_info = {".tag": "team", "root_namespace_id": "8"}
    changes, cursor = await delta(adapter, credential(include_team_spaces=True), cursor)
    assert cursor["namespace"] == "8" and len(upserted(changes)) == 4


async def test_team_linked_connection_acts_as_the_admin_and_reads_groups() -> None:
    fake = shared()
    cred = credential(scopes=["sharing.read", "team_data.member"])
    fake.overrides["team/token/get_authenticated_admin"] = httpx.Response(
        200, json={"admin_profile": {"team_member_id": "dbmid:admin"}}
    )
    await full_pass(fake.adapter(), cred)
    assert fake.requests[-1].headers["Dropbox-API-Select-User"] == "dbmid:admin"

    def members(request: httpx.Request) -> httpx.Response:
        assert "Dropbox-API-Select-User" not in request.headers
        group_id = json.loads(request.content)["group"]["group_id"]
        if group_id == "g:deleted":
            return error("group_not_found/")
        if group_id == "g:denied":
            return httpx.Response(400, text="not allowed")
        if group_id == "g:loop":
            return httpx.Response(200, json={"members": [], "has_more": True, "cursor": ""})
        profile = {
            "account_id": "dbid:ann",
            "email": "ann@example.com",
            "email_verified": True,
            "status": {".tag": "active"},
        }
        return httpx.Response(
            200, json={"members": [{"profile": profile}], "has_more": True, "cursor": "g2"}
        )

    fake.overrides["team/groups/members/list"] = members
    other = {"team_member_id": "dbmid:b", "email": "b@example.com", "status": {".tag": "active"}}
    invited = {"account_id": "dbid:i", "status": {".tag": "invited"}}
    fake.overrides["team/groups/members/list/continue"] = httpx.Response(
        200, json={"members": [{"profile": other}, {"profile": invited}], "has_more": False}
    )
    groups = await fake.adapter().fetch_group_members(
        group_ids=["g:1", "g:deleted", "g:denied", "g:loop"], decrypted_credential=cred
    )

    found = {g.group_id: [(m.provider_id, m.email) for m in g.members] for g in groups}
    assert found == {
        "g:1": [("dbid:ann", "ann@example.com"), ("dbmid:b", None)],
        "g:deleted": [],
    }


async def test_groups_stay_unread_without_a_team_connection_or_when_limited() -> None:
    fake = FakeDropbox()
    adapter = fake.adapter()
    assert (
        await adapter.fetch_group_members(group_ids=["g"], decrypted_credential=credential()) == []
    )
    assert fake.requests == []

    fake.overrides["team/groups/members/list"] = httpx.Response(429, json={})
    team = credential(scopes=["team_data.member"])
    assert await adapter.fetch_group_members(group_ids=["g"], decrypted_credential=team) == []
