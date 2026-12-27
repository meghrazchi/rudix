"""Egnyte: what the list of events leads to, and what it costs."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from tests.test_connector_egnyte import ALL, Egnyte, names, readers


@pytest.fixture
def egnyte() -> Egnyte:
    return Egnyte()


async def test_file_changes_list_only_their_folder(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    egnyte.file("/Shared/Docs", "a.txt", "edited")
    egnyte.file("/Shared/Docs", "new.txt")
    egnyte.file("/Shared/Docs", "a.png")
    for name in ("a.txt", "new.txt", "a.png"):
        egnyte.event("create", f"/shared/docs/{name}", is_folder=False)
    egnyte.event("create", "/Shared/Other/x.txt")
    egnyte.event("create", "/Private/olga/x.txt")
    changes, page = await egnyte.delta(cursor)
    # The picture may have been a text before.
    assert names(changes) == {
        "folder:Docs": False,
        "file:id-a-txt": False,
        "file:id-new-txt": False,
        "file:id-a-png": True,
    }
    assert not page.full_pass_needed
    assert [call for call in egnyte.calls if "/fs/" in call] == ["/pubapi/v1/fs/shared/docs"]


@pytest.mark.parametrize(
    ("event", "gone"),
    [
        (("delete", "/Shared/Docs/a.txt", "", {"target_group_id": "f"}), {"file:f": True}),
        (("delete", "", "/Shared/Docs/a.txt", {"source_group_id": "f"}), {"file:f": True}),
        (("delete", "/Shared/Other/a.txt", "", {"target_group_id": "f"}), {}),
        (
            ("move", "/Shared/Other/a.txt", "/Shared/Docs/a.txt", {"source_group_id": "f"}),
            {"file:f": True},
        ),
        (("move", "/Private/x/a.txt", "/Shared/Docs/a.txt", {"target_group_id": "f"}), {"file:f": True}),
        (("copy", "/Shared/Other/a.txt", "/Shared/Docs/a.txt", {"source_group_id": "f"}), {}),
    ],
)  # fmt: skip
async def test_files_that_left(egnyte: Egnyte, event: Any, gone: dict[str, bool]) -> None:
    _, cursor = await egnyte.full()
    action, target, source, data = event
    egnyte.event(action, target, source, is_folder=False, **data)
    changes, page = await egnyte.delta(cursor)
    assert names(changes) == gone and not page.full_pass_needed
    assert set(egnyte.calls) == {"/pubapi/v2/events"}


async def test_a_file_moved_inside_stays(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    del egnyte.folders["/Shared/Docs"]["files"]["id-a-txt"]
    egnyte.file("/Shared/Docs/Sub", "a.txt")
    ends = ("/Shared/Docs/Sub/a.txt", "/Shared/Docs/a.txt")
    egnyte.event("move", *ends, source_group_id="id-a-txt", target_group_id="id-a-txt")
    changes, _ = await egnyte.delta(cursor)
    moved = changes["file:id-a-txt"].item
    assert moved is not None and moved.provider_parent_id == "folder:Sub"
    # A new id leaves the old one behind.
    egnyte.event("move", *ends, source_group_id="old", target_group_id="id-a-txt")
    changes, _ = await egnyte.delta(cursor)
    assert names(changes)["file:old"] is True


async def test_a_moved_folder_and_new_permissions_reach_everything_below(egnyte: Egnyte) -> None:
    egnyte.folder("/Shared/Docs/Sub/Deep")
    egnyte.file("/Shared/Docs/Sub/Deep", "c.txt")
    _, cursor = await egnyte.full()
    for path in [path for path in egnyte.folders if path.startswith("/Shared/Docs/Sub")]:
        folder = egnyte.folders.pop(path)
        folder["permissions"] = {"users": [{"subject": "stan", "permission": "Full"}]}
        egnyte.folders[path.replace("Sub", "Moved")] = folder
    # The folder below is marked first and then covered by the one above it.
    egnyte.event("create", "/Shared/Docs/Sub/Deep/c.txt")
    egnyte.event("move", "/Shared/Docs/Moved", "/Shared/Docs/Sub", is_folder=True)
    egnyte.event("perms", "/Shared/Docs/Moved/Deep", is_folder=False)
    egnyte.event("perms", "/Shared/Other", is_folder=False)
    changes, page = await egnyte.delta(cursor)
    assert not page.full_pass_needed
    for name in ("file:id-b-txt", "file:id-c-txt"):
        assert readers(changes[name].item) == {"3"}
    # Nothing twice; the old path is gone by now, which costs one request.
    assert [call for call in egnyte.calls if "/fs/" in call] == [
        "/pubapi/v1/fs/Shared/Docs/Moved",
        "/pubapi/v1/fs/ids/folder/Deep",
        "/pubapi/v1/fs/Shared/Docs/Sub/Deep",
    ]


async def test_permissions_above_a_chosen_folder(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    for path in egnyte.folders:
        egnyte.folders[path]["permissions"] = {"users": [{"subject": "olga", "permission": "Full"}]}
    egnyte.event("perms", "/Shared")
    changes, _ = await egnyte.delta(cursor)
    assert set(changes) == ALL
    assert all(readers(change.item) == {"1"} for change in changes.values())


async def test_a_chosen_folder_with_a_new_name(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    for path in ("/Shared/Docs", "/Shared/Docs/Sub"):
        egnyte.folders[path.replace("Docs", "Papers")] = egnyte.folders.pop(path)
    egnyte.event("move", "/Shared/Papers", "/Shared/Docs", is_folder=True)
    egnyte.event("delete", "/Shared/Papers/old.txt", target_group_id="old")
    changes, page = await egnyte.delta(cursor)
    assert not page.full_pass_needed
    assert names(changes) == {**dict.fromkeys(ALL, False), "file:old": True}
    # The next run knows the new path.
    egnyte.event("delete", "/Shared/Papers/older.txt", target_group_id="older")
    changes, _ = await egnyte.delta(page.next_cursor or {})
    assert names(changes) == {"file:older": True}


@pytest.mark.parametrize(
    ("action", "target", "source", "data"),
    [
        ("delete", "/Shared/Docs/Sub", "", {"is_folder": True}),
        ("delete", "/Shared/Docs", "", {"is_folder": True}),
        ("move", "/Shared/Other/Sub", "/Shared/Docs/Sub", {"is_folder": True}),
        ("move", "/Private/olga/Docs", "/Shared/Docs", {"is_folder": True}),
        (
            "move",
            "/Shared/Docs/New",
            "/Shared/Docs/Sub",
            {"is_folder": True, "source_group_id": "1", "target_group_id": "2"},
        ),
        ("delete", "/Shared/Docs/a.txt", "", {}),
    ],
)
async def test_what_events_cannot_tell_asks_for_a_full_pass(
    egnyte: Egnyte, action: str, target: str, source: str, data: dict[str, Any]
) -> None:
    _, cursor = await egnyte.full()
    egnyte.event(action, target, source, **data)
    changes, page = await egnyte.delta(cursor)
    assert page.full_pass_needed
    assert not any(change.is_deleted for change in changes.values())


async def test_folders_elsewhere_do_not_matter(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    egnyte.event("move", "/Shared/Else", "/Shared/Other", is_folder=True)
    egnyte.event("delete", is_folder=True)
    egnyte.event("restore", "/Shared/Docs/Sub", is_folder=True)
    changes, page = await egnyte.delta(cursor)
    assert set(changes) == {"folder:Sub", "file:id-b-txt"} and not page.full_pass_needed


async def test_an_event_without_details(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    egnyte.events.append({"id": 1, "type": "file_system"})
    assert (await egnyte.delta(cursor))[1].full_pass_needed


async def test_a_position_that_expired(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    egnyte.oldest = 5
    changes, page = await egnyte.delta(cursor)
    assert (changes, page.full_pass_needed) == ({}, True)


async def test_events_that_repeat_are_an_error(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    egnyte.replace["/pubapi/v2/events"] = [httpx.Response(200, json={"latest_id": 0, "events": []})]
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await egnyte.delta(cursor)


async def test_many_deletions_are_left_to_a_full_pass(egnyte: Egnyte) -> None:
    for number in range(30):
        egnyte.file("/Shared/Docs", f"n{number}.txt")
    _, cursor = await egnyte.full()
    for number in range(25):
        egnyte.event("delete", f"/Shared/Docs/n{number}.txt", target_group_id=f"id-n{number}-txt")
    changes, page = await egnyte.delta(cursor)
    assert (changes, page.full_pass_needed) == ({}, True)


async def test_more_changes_than_a_full_pass_costs(egnyte: Egnyte) -> None:
    _, cursor = await egnyte.full()
    for number in range(21):
        egnyte.event("create", f"/Shared/Docs/{number}/x.txt")
    assert (await egnyte.delta(cursor))[1].full_pass_needed
    assert egnyte.calls == ["/pubapi/v2/events"]
    egnyte.events = []
    for _ in range(2500):
        egnyte.event("create", "/Shared/Other/x.txt")
    egnyte.calls.clear()
    assert (await egnyte.delta(cursor))[1].full_pass_needed
    assert len(egnyte.calls) == 21
