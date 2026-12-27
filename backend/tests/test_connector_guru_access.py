"""Guru connector: who can read a card."""

from __future__ import annotations

from typing import Any

import pytest

from app.domains.connectors.providers.guru.access import (
    collection_groups,
    folder_groups,
    person,
    shared_with,
)
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    Download,
)
from tests.test_connector_guru_support import (
    Answer,
    Fake,
    card,
    credential,
    full,
    readers,
    user,
)


async def test_folder_paths_and_folder_grants() -> None:
    nested = {"id": "f2", "title": "Partners"}
    fake = Fake(
        card("a", boards=[nested, {"id": "../bad"}, {"id": "f9", "removed": True}, "x"]),
        card("b", boards=None, shareStatus="PUBLIC"),
    )
    fake.parents = {
        "f2": {"id": "f1", "title": "Guides"},
        "f1": {"id": "h", "title": "Home", "home": True},
    }
    fake.folder_permissions = {"f2": ["g2"]}
    items, _ = await full(fake)
    assert readers(items["a"].access) == {"g1", "g2"}
    assert readers(items["b"].access) == {"g1"}
    file = await fake.adapter().download_file_content(
        provider_item_id="a", mime_type=None, decrypted_credential=credential()
    )
    assert isinstance(file, Download)
    text = file[0].decode()
    assert "Folders: Guides / Partners\n" in text and "Verification: Verified" in text
    assert file[1:] == ("Title a.txt", "text/plain") and readers(file.access) == {"g1", "g2"}


async def test_folder_cycle_ends_and_unreadable_folders_add_nothing() -> None:
    fake = Fake(card("a", boards=[{"id": "f1", "title": ""}]), card("b", boards=None))
    fake.parents = {"f1": {"id": "f1", "title": "Loop"}}
    fake.fail["/folders/f1/effectivepermissions"] = lambda: Answer(403)
    fake.fail["/cards/b/folders"] = lambda: Answer(403)
    items, _ = await full(fake)
    assert readers(items["a"].access) == {"g1"} and readers(items["b"].access) == {"g1"}


async def test_private_card_is_for_named_people_who_open_the_collection() -> None:
    fake = Fake(
        card(
            "a",
            shareStatus="PRIVATE",
            originalOwner=user("ann"),
            collaborators=[
                {"type": "user", "id": "outsider@example.test"},
                {"type": "user", "id": "ann@example.test", "removed": True},
                {"type": "user-group", "id": "g2"},
                {"type": "user-group"},
                {"type": "something"},
            ],
        )
    )
    fake.members["g1"].append(user("cat"))
    items, _ = await full(fake)
    assert readers(items["a"].access) == {"ann@example.test", "cat@example.test"}
    assert {r.email for r in items["a"].access.readers} == readers(items["a"].access)


@pytest.mark.parametrize(
    "path", ["/cards/a/extended", "/collections/c1/groups", "/groups/g1/members"]
)
async def test_private_card_never_opens_when_something_cannot_be_read(path: str) -> None:
    fake = Fake(card("a", shareStatus="PRIVATE", originalOwner=user("ann")))
    fake.fail[path] = lambda: Answer(403)
    items, _ = await full(fake)
    access = items["a"].access
    assert access.mode is ItemAccessMode.unknown or not access.readers


@pytest.mark.parametrize("change", [{"shareStatus": None}, {"shareStatus": "NEW"}])
async def test_unknown_sharing_is_closed(change: dict[str, Any]) -> None:
    fake = Fake(card("a", **change))
    items, _ = await full(fake)
    assert items["a"].access == ItemAccess.unknown()


async def test_unreadable_collection_access_is_closed() -> None:
    fake = Fake(card("a"), card("b"))
    fake.fail["/collections/c1/groups"] = lambda: Answer(403)
    items, _ = await full(fake)
    assert items["a"].access == ItemAccess.unknown()


async def test_group_members() -> None:
    fake = Fake()
    fake.members["g1"] += [
        user("new", status="PENDING"),
        user("bot", userType="KNOWLEDGE_AGENT"),
        {"status": "ACTIVE"},
    ]
    fake.fail["/groups/g2/members"] = lambda: Answer(403)
    found = await fake.adapter().fetch_group_members(
        group_ids=["g1", "g2", "deleted", "../x"], decrypted_credential=credential()
    )
    assert {group.group_id: [m.email for m in group.members] for group in found} == {
        "g1": ["ann@example.test", "bob@example.test"],
        "deleted": [],
    }
    assert (
        await fake.adapter().fetch_group_members(group_ids=[], decrypted_credential=credential())
        == []
    )


def test_permission_rules() -> None:
    rows = [
        {"groupId": "viewer", "objectRole": {"permissions": ["COLLECTION_VIEW"]}},
        {"groupId": "blind", "role": "MEMBER", "objectRole": {"permissions": ["GROUP_MANAGE"]}},
        {"group": {"id": "nested"}, "role": "AUTHOR"},
        {"groupId": "strange", "role": "?"},
        {"role": "MEMBER"},
    ]
    assert collection_groups(rows) == {"viewer", "nested"}
    assert folder_groups({"boardPermissions": "x"}) == frozenset()
    assert person(None) is None


def test_odd_permission_rows_and_card_without_author() -> None:
    rows = [{"permissions": [{"role": "?", "group": {"id": "g"}}, {"role": "MEMBER"}]}]
    assert folder_groups({"boardPermissions": rows}) == frozenset()
    assert shared_with({"collaborators": None}) == (set(), set())


async def test_shared_folders_and_groups_are_read_once_a_call() -> None:
    folder = {"id": "f7", "title": "Loose"}
    cards = [card(n, boards=[folder], content="<b>bold</b>") for n in ("a", "b")]
    private = [
        card(n, shareStatus="PRIVATE", originalOwner=user("ann"), boards=[]) for n in ("c", "d")
    ]
    fake = Fake(*cards, *private)
    items, _ = await full(fake)
    assert readers(items["c"].access) == readers(items["d"].access) == {"ann@example.test"}
    for path in (
        "/folders/f7/parent",
        "/folders/f7/effectivepermissions",
        "/groups/g1/members",
    ):
        assert fake.calls.count(path) == 1


async def test_links_of_a_single_card_are_not_paging_of_a_list() -> None:
    fake = Fake(card("a", shareStatus="PRIVATE", originalOwner=user("ann")))
    more = '<https://api.getguru.com/api/v1/cards/a?page=2>; rel="next-page"'
    fake.fail["/cards/a/extended"] = lambda: Answer(
        200, json=fake.cards["a"], headers={"link": more}
    )
    items, _ = await full(fake)
    assert readers(items["a"].access) == {"ann@example.test"}
