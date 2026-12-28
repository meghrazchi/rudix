"""The Wrike connector: full passes, changes, readers, and groups."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.domains.connectors.providers.wrike.access import Directory, Folder, Tree
from app.domains.connectors.providers.wrike.adapter import WrikeAdapter
from app.domains.connectors.providers.wrike.normalizer import file_mime
from app.domains.connectors.providers.wrike.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.wrike.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    Download,
    MissingItem,
)
from tests.test_connector_wrike_support import Account

SPACE, LAUNCH, NOTES = "IEAAAAAAI4SPACE1", "IEAAAAAAI4LAUNCH", "IEAAAAAAI4NOTES1"
SPACE_GROUP = f"space:{SPACE}"


def readers(item: object) -> set[str]:
    access: ItemAccess = item.access  # type: ignore[attr-defined]
    return {reader.provider_id for reader in access.readers}


async def test_the_contract_and_the_registration() -> None:
    account = Account()
    assert PROVIDER_KEY == REGISTRATION.key == "wrike"
    assert isinstance(ADAPTER, WrikeAdapter)
    await run_adapter_contract_suite(
        account.adapter,
        organization_id=account.organization_id,
        connection_id="00000000-0000-0000-0000-000000000001",
        credential=account.credential,
    )


async def test_a_full_pass_reads_projects_tasks_and_files_with_their_readers() -> None:
    account = Account()
    items, cursor = await account.full()
    assert set(items) == {f"project:{LAUNCH}", "task:T1", "task:T4", "task:T5", "attachment:A3"}
    assert readers(items["task:T4"]) == {SPACE_GROUP}
    assert readers(items["task:T1"]) == {SPACE_GROUP, "KUAAAAA4"}
    assert readers(items["task:T5"]) == {SPACE_GROUP, "KUAAAAA4", "KUAAAAA5"}
    assert items["task:T1"].provider_parent_id == f"project:{LAUNCH}"
    assert items["attachment:A3"].access == items["task:T1"].access
    assert items["task:T1"].access.readers[0].email is None  # a group
    assert set(cursor) == {"config", "since", "people", "tree", "failed"}
    assert json.loads(json.dumps(cursor)) == cursor
    again, _ = await account.full()
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in items.items()
    }
    assert all(r.method == "GET" and r.url.host == "www.wrike.com" for r in account.calls)


async def test_changes_arrive_and_a_quiet_delta_gives_nothing() -> None:
    account = Account()
    _, cursor = await account.full()
    changes, cursor, full = await account.delta(cursor)
    assert (changes, full) == ({}, False)
    account.service.edit()
    changes, cursor, full = await account.delta(cursor)
    assert "task:T1" in changes and not full
    assert b"Run alpha" in (await account.download("task:T1"))[0]
    account.service.rename()
    account.service.new()
    changes, cursor, _ = await account.delta(cursor)
    assert changes["task:T1"].title == "Printer is gone"
    assert any(item.title.startswith("Arrived later") for item in changes.values())


async def test_new_comments_and_files_bring_their_task_or_project() -> None:
    account = Account()
    _, cursor = await account.full()
    service = account.service
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    service.comments.append(
        {"id": "C90", "authorId": "KUNOBODY", "taskId": "T4", "text": "hm", "createdDate": now}
    )
    # A comment on a task elsewhere in the account is passed over.
    service.comments.append(
        {"id": "C91", "authorId": "KUNOBODY", "taskId": "T6", "text": "no", "createdDate": now}
    )
    service.files["A90"] = {
        "id": "A90",
        "name": "Charter.pdf",
        "type": "Wrike",
        "size": 3,
        "createdDate": now,
        "folderId": LAUNCH,
    }
    changes, _, full = await account.delta(cursor, page_size=1)
    assert not full
    assert set(changes) == {"task:T4", f"project:{LAUNCH}", "attachment:A90"}


async def test_a_task_in_the_recycle_bin_named_by_a_comment_is_removed() -> None:
    account = Account()
    _, cursor = await account.full()
    account.service.delete()
    account.service._say("T1", "gone")
    changes, _, _ = await account.delta(cursor)
    assert changes == {"task:T1": None}


@pytest.mark.parametrize("scope", ["RbTask", "Other"])
async def test_a_listed_task_that_is_no_task_any_more(scope: str) -> None:
    account = Account()
    task = {**account.service.tasks["T4"], "scope": scope}
    account.on(f"{SPACE}/tasks", json={"data": [task, {"scope": "WsTask"}]})
    items, _ = await account.full()
    assert "task:T4" not in items


async def test_changes_that_cannot_show_everything_ask_for_a_full_pass() -> None:
    account = Account()
    _, cursor = await account.full()
    old = {**cursor, "since": "2020-01-01T00:00:00Z"}
    assert (await account.delta(old))[2]
    assert (await account.delta({**cursor, "people": "other"}))[2]
    assert (await account.delta({**cursor, "tree": "other"}))[2]
    assert (await account.delta({**cursor, "tree": None}))[2]
    assert (await account.delta({**cursor, "config": "other"}))[2]
    assert (await account.delta({}))[2]
    # Somebody lost access to a folder above: readers changed without any task changing.
    account.service.folders[LAUNCH]["sharedIds"] = []
    assert (await account.delta(cursor))[2]


async def test_a_busy_account_does_not_force_full_passes() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    # A new person, and a new project with an old task that was moved in from elsewhere.
    service.contacts["KUNEW001"] = {**service.contacts["KUAAAAA1"], "id": "KUNEW001"}
    new = {**service.folders[LAUNCH], "id": "IEAAAAAAI4NEW001", "title": "New"}
    below = {**service.folders[NOTES], "id": "IEAAAAAAI4NEW002", "parentIds": [new["id"]]}
    service.folders.update({new["id"]: new, below["id"]: below})
    service.tasks["T6"]["parentIds"] = [below["id"]]
    changes, cursor, full = await account.delta(cursor)
    assert not full
    assert set(changes) == {"project:IEAAAAAAI4NEW001", "task:T6"}
    assert (await account.delta(cursor))[0] == {}


async def test_what_can_take_readers_or_items_away_asks_for_a_full_pass() -> None:
    account = Account(trust_inherited_sharing=False)
    service = account.service
    _, cursor = await account.full()
    vera = service.contacts["KUAAAAA2"]["profiles"][0]
    before = dict(vera)
    for change in ({"active": False}, {"email": "x@y.test"}):
        vera.update(change)
        assert (await account.delta(cursor))[2]
        vera.update(before)
    assert not (await account.delta(cursor))[2]
    service.folders[NOTES]["scope"] = "RbFolder"
    assert (await account.delta(cursor))[2]


async def test_other_readers_of_a_project_only_bring_the_project_without_inheritance() -> None:
    account = Account(trust_inherited_sharing=False)
    _, cursor = await account.full()
    account.service.folders[LAUNCH]["sharedIds"] = ["KUAAAAA1"]
    changes, _, full = await account.delta(cursor)
    assert not full and set(changes) == {f"project:{LAUNCH}"}
    assert readers(changes[f"project:{LAUNCH}"]) == {"KUAAAAA1"}


async def test_a_long_list_of_new_comments_is_asked_for_shorter_times() -> None:
    account = Account()
    _, cursor = await account.full()
    asked: list[dict] = []

    def cut(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("/api/v4/comments"):
            return None
        asked.append(json.loads(request.url.params["createdDate"]))
        rows = [{"taskId": "T1"}] * (1000 if len(asked) == 1 else 1)
        return httpx.Response(200, json={"data": rows})

    account.override = cut
    changes, _, full = await account.delta(cursor)
    assert not full and "task:T1" in changes and len(asked) == 3
    assert asked[1]["start"] == asked[0]["start"] and asked[1]["end"] == asked[2]["start"]
    account.on("/api/v4/comments", json={"data": [{"taskId": "T1"}] * 1000})
    assert (await account.delta(cursor))[2]


async def test_a_location_that_fails_or_comes_back_asks_for_a_full_pass_once() -> None:
    account = Account(locations=[LAUNCH, NOTES])
    _, cursor = await account.full()
    account.on(f"{NOTES}/tasks", 403, json={})
    assert (await account.delta(cursor))[2]
    _, cursor = await account.full()
    # Known by now: the other location goes on with changes alone.
    _, cursor, full = await account.delta(cursor)
    assert not full
    account.override = None
    assert (await account.delta(cursor))[2]


async def test_a_new_folder_that_cannot_be_listed_asks_for_a_full_pass() -> None:
    account = Account()
    _, cursor = await account.full()
    new = {**account.service.folders[NOTES], "id": "IEAAAAAAI4NEW001"}
    account.service.folders[new["id"]] = new
    account.on(f"{new['id']}/tasks", 403, json={})
    assert (await account.delta(cursor))[2]


async def test_new_settings_stop_a_running_full_pass() -> None:
    account = Account()
    page = await account.adapter.list_items(**account._arguments({}, 1))
    account.credential["include_attachments"] = False
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await account.adapter.list_items(**account._arguments(page.next_cursor, 1))


async def test_a_full_pass_goes_on_after_a_restart_in_the_middle() -> None:
    account = Account()
    whole, _ = await account.full(page_size=1)
    page = await account.adapter.list_items(**account._arguments({}, 1))
    seen = {item.provider_item_id for item in page.items}
    cursor = json.loads(json.dumps(page.next_cursor))
    while page.has_more:
        account.adapter = account.new_adapter()
        page = await account.adapter.list_items(**account._arguments(cursor, 1))
        seen |= {item.provider_item_id for item in page.items}
        cursor = json.loads(json.dumps(page.next_cursor))
    assert seen == set(whole)


async def test_files_can_be_left_out() -> None:
    account = Account(include_attachments=False)
    items, cursor = await account.full()
    assert not any(key.startswith("attachment:") for key in items)
    account.service.edit()
    changes, _, _ = await account.delta(cursor)
    assert "task:T1" in changes
    assert not any(r.url.path.endswith("attachments") for r in account.calls)


@pytest.mark.parametrize(
    ("plan", "trusted", "inherited"),
    [
        ("Business", False, False),
        ("Free", False, False),
        ("Enterprise", False, False),
        ("Enterprise", True, True),
    ],
)
async def test_inheritance_needs_the_word_of_the_admin_whatever_the_plan(
    plan: str, trusted: bool, inherited: bool
) -> None:
    account = Account(trust_inherited_sharing=trusted)
    body = {"data": [{"id": "IEAAAAAA", "subscription": {"type": plan}}]}
    account.on("/account", json=body)
    account.service.tasks["T4"]["sharedIds"] = ["KUAAAAA2", "KUGROUP1", "KUAAAAA6", "NOBODY"]
    items, _ = await account.full()
    direct = {"KUAAAAA2", "group:KUGROUP1"}
    assert readers(items["task:T4"]) == (direct | {SPACE_GROUP} if inherited else direct)
    if not inherited:
        # Nothing is shared with the task itself, so nobody is proven to read it.
        assert items["task:T1"].access == ItemAccess.unknown()
        assert readers(items[f"project:{LAUNCH}"]) == {"KUAAAAA4"}
        emails = {r.email for r in items["task:T4"].access.readers}
        assert "vera@alpha.example.test" in emails


@pytest.mark.parametrize("opened", [False, True])
async def test_public_spaces_open_to_regular_users_only_when_the_admin_says_so(
    opened: bool,
) -> None:
    account = Account(open_public_spaces=opened)
    account.service.spaces[SPACE]["accessType"] = "Public"
    items, _ = await account.full()
    assert ("everyone:account" in readers(items["task:T4"])) is opened
    assert items["task:T4"].access.mode.value == "restricted"


async def test_subtasks_get_the_sharing_of_their_parents() -> None:
    account = Account()
    service = account.service
    parent = {**service.tasks["T4"], "id": "P1", "sharedIds": ["KUAAAAA4"], "superTaskIds": ["P2"]}
    top = {**parent, "id": "P2", "sharedIds": ["KUAAAAA5"], "superTaskIds": ["P1", "T4"]}
    service.tasks["T4"]["superTaskIds"] = ["P1"]
    service.tasks["T1"]["superTaskIds"] = ["P1", "MISSING"]
    service.tasks.update(P1=parent, P2=top)
    parent["parentIds"] = top["parentIds"] = []
    items, _ = await account.full()
    assert {"KUAAAAA4", "KUAAAAA5"} <= readers(items["task:T4"])
    assert {"KUAAAAA4", "KUAAAAA5"} <= readers(items["task:T1"])


@pytest.mark.parametrize(
    "changes",
    [
        {"size": 900_000_000},
        {"size": 0},
        {"currentAttachmentId": "A999"},
        {"type": "Google"},
        {"name": "Photo.png"},
    ],
)
def test_files_of_another_kind_are_not_read(changes: dict) -> None:
    file = {"id": "A1", "name": "a.txt", "type": "Wrike", "size": 1}
    assert file_mime(file) == "text/plain"
    assert file_mime({**file, **changes}) is None


def test_folders_that_contain_each_other_end_and_nothing_shared_is_unknown() -> None:
    tree = Tree(Directory({}, frozenset(), {}), inherit=True, open_public_spaces=False)
    tree.folders["A"] = Folder("A", ("B",), None, True)
    tree.folders["B"] = Folder("B", ("A",), None, True)
    assert tree.folder_access("A") == ItemAccess.unknown()
    assert tree.task_access({}, []) == ItemAccess.unknown()


async def test_a_long_chain_of_parent_tasks_is_followed_only_so_far() -> None:
    account = Account()
    tasks = account.service.tasks
    for number in range(1, 8):
        tasks[f"P{number}"] = {
            **tasks["T4"],
            "id": f"P{number}",
            "parentIds": [],
            "sharedIds": ["KUAAAAA4"] if number == 7 else [],
            "superTaskIds": [f"P{number + 1}"],
        }
    tasks["T4"]["superTaskIds"] = ["P1"]
    items, _ = await account.full()
    assert "KUAAAAA4" not in readers(items["task:T4"])


async def test_files_that_cannot_be_read_and_members_that_are_nobody() -> None:
    account = Account()
    service = account.service
    for name, changes in (
        ("Photo.png", {}),
        ("Huge.pdf", {"size": 900_000_000}),
        ("Old.pdf", {"currentAttachmentId": "A999"}),
    ):
        service._attach("T4", name, b"x", **changes)
    service.files["A90"] = {"id": "A90", "name": "x.png", "type": "Wrike", "folderId": LAUNCH}
    service.members[SPACE].append("KUAAAAA6")
    items, _ = await account.full()
    assert [key for key in items if key.startswith("attachment:")] == ["attachment:A3"]
    assert await account.members(SPACE_GROUP) == {SPACE_GROUP: {"olga", "vera", "tim"}}


async def test_projects_over_several_pages_and_changed_ones_in_a_delta() -> None:
    account = Account()
    account.service.folders[NOTES]["project"] = {"status": "Red"}
    items, cursor = await account.full(page_size=1)
    assert f"project:{NOTES}" in items and f"project:{LAUNCH}" in items
    account.service.folders[NOTES]["updatedDate"] = datetime.now(UTC).isoformat()
    changes, _, _ = await account.delta(cursor)
    assert f"project:{NOTES}" in changes and f"project:{LAUNCH}" not in changes


async def test_group_members() -> None:
    account = Account()
    found = await account.members(
        SPACE_GROUP, "group:KUGROUP1", "everyone:account", "group:GONE", "space:GONE", "other:x"
    )
    assert found == {
        SPACE_GROUP: {"olga", "vera", "tim"},
        "group:KUGROUP1": {"vera", "tim"},
        # Not the external person, the collaborator, or the deactivated one.
        "everyone:account": {"olga", "vera", "tim"},
        "group:GONE": set(),
        "space:GONE": set(),
    }


async def test_groups_that_cannot_be_read_are_left_out() -> None:
    account = Account()
    account.on("/groups/KUGROUP1", 403, json={})
    found = await account.members("group:KUGROUP1", SPACE_GROUP)
    assert found == {SPACE_GROUP: {"olga"}}
    account.on("/groups/KUGROUP2", 403, json={})
    assert await account.members("group:KUGROUP1") == {"group:KUGROUP1": {"vera"}}
    account.on(f"/spaces/{SPACE}", json={"data": [{"id": SPACE}]})
    assert await account.members(SPACE_GROUP) == {}


async def test_nested_groups_that_name_each_other_end() -> None:
    account = Account()
    account.service.groups["KUGROUP2"]["childIds"] = ["KUGROUP1", "KUGROUP2"]
    assert await account.members("group:KUGROUP1") == {"group:KUGROUP1": {"vera", "tim"}}


async def test_an_outage_keeps_what_was_read_of_the_groups() -> None:
    account = Account()
    account.on("/groups/KUGROUP2", 503, json={})
    assert await account.members("everyone:account", "group:KUGROUP1") == {
        "everyone:account": {"olga", "vera", "tim"}
    }
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.members("group:KUGROUP1")


async def test_downloads_hand_out_the_listed_text_or_read_again_with_the_readers() -> None:
    account = Account()
    items, _ = await account.full()
    metadata = items["task:T1"].metadata
    calls = len(account.calls)
    remembered = await account.download("task:T1", metadata)
    assert len(account.calls) == calls and not isinstance(remembered, Download)
    for item_id in ("task:T1", f"project:{LAUNCH}"):
        again = await account.download(item_id, items[item_id].metadata)
        again = await account.download(item_id, items[item_id].metadata)
        assert isinstance(again, Download)
        assert readers(again) == readers(items[item_id])
    assert (await account.download("task:T1"))[0] == remembered[0]
    content, name, mime = await account.download("attachment:A3")
    assert (content, name, mime) == (b"the plan alpha", "Plan.txt", "text/plain")


async def test_a_remembered_text_never_replaces_a_newer_listing() -> None:
    account = Account()
    await account.full()
    account.service.edit()
    newer = await account.download("task:T1", {"text_sha": "what another worker listed"})
    assert isinstance(newer, Download) and b"on fire" in newer[0]


async def test_a_file_of_a_project_has_the_readers_of_the_project() -> None:
    account = Account()
    account.service.files["A3"].update(folderId=LAUNCH, taskId=None)
    found = await account.download("attachment:A3")
    assert isinstance(found, Download) and readers(found) == {SPACE_GROUP, "KUAAAAA4"}


@pytest.mark.parametrize("item_id", ["folder:x", "task:..", "task:", "attachment:a/b"])
async def test_other_ids_have_no_download(item_id: str) -> None:
    account = Account()
    assert await account.download(item_id) is None
    assert not account.calls


@pytest.mark.parametrize(
    ("item_id", "change"),
    [
        ("task:T1", {"scope": "RbTask"}),
        ("task:T404", {}),
        ("attachment:A3", {"size": 0}),
        ("attachment:A3", {"taskId": None}),
        (f"project:{NOTES}0", {}),
    ],
)
async def test_what_cannot_be_read_is_a_content_error(item_id: str, change: dict) -> None:
    account = Account()
    target = account.service.tasks.get("T1") if item_id.startswith("task") else None
    (target if target is not None else account.service.files["A3"]).update(change)
    with pytest.raises(ConnectorContentError):
        await account.download(item_id)


async def test_a_project_in_the_recycle_bin_is_not_read() -> None:
    account = Account()
    account.service.folders[LAUNCH]["scope"] = "RbFolder"
    with pytest.raises(ConnectorContentError):
        await account.download(f"project:{LAUNCH}")


def missing(item_id: str, parent: str | None = None) -> MissingItem:
    return MissingItem(item_id, "issue", parent)


async def gone(account: Account, *items: MissingItem) -> set[str]:
    return await account.adapter.find_gone(
        items=items, provider_source_id=None, decrypted_credential=account.credential
    )


async def test_only_what_is_really_gone_is_gone() -> None:
    account = Account()
    account.service.tasks["T5"]["scope"] = "RbTask"
    account.service.tasks["T7"] = {**account.service.tasks["T4"], "id": "T7", "scope": "WsOdd"}
    found = await gone(
        account,
        missing("task:T1"),
        missing("task:T404"),
        missing("task:T5"),
        missing("task:T6"),  # in the space that was not chosen
        missing("task:T7"),
        missing(f"project:{LAUNCH}"),
        missing(f"project:{NOTES}"),  # no project any more
        missing("project:IEAAAAAAI4GONE00"),
        missing("attachment:A3", "task:T1"),
        missing("attachment:A9", "task:T1"),
        missing("attachment:A8", "task:T404"),
        missing("attachment:A7", f"project:{LAUNCH}"),
        missing("attachment:A3"),
        missing("attachment:A404"),
        missing("other:1"),
        missing("task:.."),
    )
    assert found == {
        "task:T404",
        "task:T5",
        "task:T6",
        f"project:{NOTES}",
        "project:IEAAAAAAI4GONE00",
        "attachment:A9",
        "attachment:A8",
        "attachment:A7",
        "attachment:A404",
    }


async def test_project_in_the_recycle_bin_and_files_that_were_switched_off_are_gone() -> None:
    account = Account(include_attachments=False)
    account.service.folders[LAUNCH]["scope"] = "RbFolder"
    found = await gone(account, missing(f"project:{LAUNCH}"), missing("attachment:A3"))
    assert found == {f"project:{LAUNCH}", "attachment:A3"}


@pytest.mark.parametrize("status", [400, 403])
async def test_unclear_or_refused_answers_about_missing_items(status: int) -> None:
    account = Account()
    refused = httpx.Response(status, json={})
    account.override = lambda request: (
        refused if request.url.path.endswith(("/tasks/T1", "/attachments")) else None
    )
    found = await gone(
        account,
        missing("task:T1"),
        missing("attachment:A9", "task:T4"),
        missing("attachment:A3", "task:T1"),
    )
    expected = {"task:T1", "attachment:A9", "attachment:A3"}
    assert found == (expected if status == 403 else set())


async def test_an_unreadable_folder_entry_is_unclear() -> None:
    account = Account()
    account.on("/folders/BROKEN", json={"data": [{}]})
    assert await gone(account, missing("project:BROKEN")) == set()


@pytest.mark.parametrize(("status", "removed"), [(400, False), (403, True), (404, True)])
async def test_items_of_a_location_that_is_refused_go(status: int, removed: bool) -> None:
    """The task itself can still be read: it is only in a location that is closed now."""
    account = Account(locations=[SPACE, "IEAAAAAAI4SPACE2"])
    items, _ = await account.full()
    assert "task:T6" in items
    account.adapter = account.new_adapter()
    account.on("/folders/IEAAAAAAI4SPACE2/folders", status, json={})
    assert await gone(account, missing("task:T6"), missing("task:T1")) == (
        {"task:T6"} if removed else set()
    )


async def test_the_next_delta_starts_before_the_last_run() -> None:
    account = Account()
    _, cursor = await account.full()
    since = datetime.fromisoformat(cursor["since"])
    account.calls.clear()
    await account.delta(cursor)
    listing = next(r for r in account.calls if r.url.path.endswith(f"{SPACE}/tasks"))
    start = json.loads(listing.url.params["updatedDate"])["start"]
    assert since - datetime.fromisoformat(start) == timedelta(minutes=10)
