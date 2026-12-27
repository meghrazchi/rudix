"""Asana: full passes, changes, access of tasks, and texts."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.asana import adapter as adapter_module
from app.domains.connectors.providers.asana import documents, walker
from app.domains.connectors.providers.asana.normalizer import parse_time
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)
from tests.test_connector_asana_fake import CONNECTION, ORG, FakeAsana, error, ok, project, task


def _comment(gid: str, text: str, when: str, **changes: Any) -> dict[str, Any]:
    return {
        "gid": gid,
        "text": text,
        "created_at": when,
        "resource_subtype": "comment_added",
        "created_by": {"gid": "7", "name": "Vera"},
        **changes,
    }


async def test_contract_suite() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": ok([task()])}
    await run_adapter_contract_suite(
        fake.adapter, organization_id=ORG, connection_id=CONNECTION, credential=fake.credential
    )


async def test_repeat_gives_the_same_items_and_the_delta_asks_with_overlap() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": ok([task()])}
    first, cursor = await fake.full()
    again, _ = await fake.full()
    assert set(first) == {"project:1", "task:10"}
    assert {k: v.content_hash for k, v in first.items()} == {
        k: v.content_hash for k, v in again.items()
    }
    assert all("modified_since" not in asked for asked in fake.asked("/tasks"))
    changed, page = await fake.delta(cursor)
    assert fake.asked("/tasks")[-1]["modified_since"] == "2026-12-27T11:50:00Z"
    assert set(changed) == {"project:1", "task:10"}
    assert walker.is_between_runs(page.next_cursor)


async def test_text_of_a_task() -> None:
    fields = [
        {"gid": "3", "name": "Status", "display_value": "Blue", "privacy_setting": "public"},
        {"gid": "4", "name": "Size", "display_value": "L", "privacy_setting": "public_with_guests"},
        {"gid": "5", "name": "Size", "display_value": "XL", "privacy_setting": "public"},
        {"gid": "6", "name": "Salary", "display_value": "secret", "privacy_setting": "private"},
        {"gid": "7", "name": "Unclear", "display_value": "hidden"},
        {"gid": "8", "name": "Empty", "display_value": None, "privacy_setting": "public"},
    ]
    full_task = task(
        name="  Fix\nthe door ",
        notes="It squeaks",
        completed=True,
        assignee={"gid": "7", "name": "Vera"},
        due_on="2027-01-02",
        custom_fields=fields,
        permalink_url="https://app.asana.com/1/2/task/10",
    )
    comments = [
        _comment("22", "later", "2026-12-02T10:00:00Z", created_by=None),
        _comment("23", "assigned to you", "2026-12-02T09:00:00Z", resource_subtype="assigned"),
        _comment("21", "earlier", "2026-12-01T10:00:00Z"),
    ]
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project()),
        "/tasks": ok([full_task]),
        "/tasks/10": ok(full_task),
        "/tasks/10/stories": ok(comments),
    }
    items, _ = await fake.full()
    item = items["task:10"]
    expected = (
        "Fix the door\n\nStatus: Completed\nAssignee: Vera\nDue: 2027-01-02\n"
        "Status (custom field): Blue\nSize: L\nSize (5): XL\n\nIt squeaks\n\n"
        "Vera (2026-12-01 10:00 UTC):\nearlier\n\n"
        "Unknown person (2026-12-02 10:00 UTC):\nlater\n"
    )
    asked = len(fake.requests)
    assert await fake.text("task:10") == expected
    assert len(fake.requests) == asked, "the text of the listing is used"
    assert await fake.text("task:10") == expected, "and read again when it is not there any more"
    assert (item.title, item.source_url) == ("Fix the door", "https://app.asana.com/1/2/task/10")
    assert item.provider_parent_id == "project:1"
    assert fake.asked("/tasks/10/stories")[0]["sort_ascending"] == "false"


async def test_text_of_a_project() -> None:
    status = {"gid": "9", "title": "Late", "text": "Two weeks", "created_at": "2026-12-01T10:00Z"}
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project(owner={"name": "Olga"}, notes="Why", current_status=status)),
        "/tasks": ok([]),
    }
    items, _ = await fake.full()
    words = "Status update by an unknown person (2026-12-01 10:00 UTC):\nLate\nTwo weeks\n"
    text = f"Project 1\n\nOwner: Olga\n\nWhy\n\n{words}"
    assert await fake.text("project:1") == text
    assert await fake.text("project:1") == text
    # A foreign address is not taken over.
    fake.routes["/projects/1"] = ok(project(permalink_url="https://evil.example.test/"))
    items, _ = await fake.full()
    assert items["project:1"].source_url == "https://app.asana.com/0/0/1"


async def test_very_long_text_is_not_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(adapter_module, "MAX_REMEMBERED_CHARS", 30)
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": ok([])}
    await fake.full()
    fake.routes["/projects/1"] = ok(project(notes="n" * 40))
    await fake.full()
    asked = len(fake.requests)
    assert "n" * 40 in await fake.text("project:1")
    assert len(fake.requests) == asked + 1


async def test_a_cut_list_of_comments_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(documents, "MAX_COMMENT_PAGES", 2)

    def stories(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("offset", "0"))
        return ok([_comment(f"{90 - page}", f"note {page}", "bad time")], offset=str(page + 1))

    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project()),
        "/tasks": ok([task()]),
        "/tasks/10/stories": stories,
    }
    await fake.full()
    text = await fake.text("task:10")
    assert "Note: Only the latest comments are included." in text
    assert text.index("note 1") < text.index("note 0"), "comments without a time keep their order"


def test_times() -> None:
    assert parse_time(None, "2026-01-02T03:04:05").isoformat() == "2026-01-02T03:04:05+00:00"
    assert parse_time("never").year == 1970


# -- access ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("projects", "mode", "groups"),
    [
        (("1",), "restricted", ["project:1"]),
        (("1", "2"), "restricted", ["project:1", "project:2"]),
        # Whoever can open one of the projects can open the task.
        (("1", "3"), "restricted", ["project:1", "project:3"]),
        # Not chosen: its readers are unknown here and get nothing.
        (("1", "9"), "restricted", ["project:1"]),
        (("4",), "unknown", []),
        (("1", "4"), "restricted", ["project:1"]),
        ((), "unknown", []),
    ],
)
async def test_readers_of_a_task(projects: tuple[str, ...], mode: str, groups: list[str]) -> None:
    fake = FakeAsana(projects=["1", "2", "3", "4"])
    fake.routes = {
        "/projects/1": ok(project("1")),
        "/projects/2": ok(project("2", "private_to_team")),
        "/projects/3": ok(project("3", "public_to_workspace")),
        "/projects/4": ok(project("4", None)),
        "/tasks": lambda request: ok(
            [task(projects=projects)] if request.url.params["project"] == "1" else []
        ),
    }
    items, _ = await fake.full()
    access = items["task:10"].access
    assert (access.mode, [r.provider_id for r in access.readers]) == (mode, groups)
    assert items["project:4"].access == ItemAccess.unknown()


async def test_a_task_without_a_list_of_projects_is_closed() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project(privacy="public_to_workspace")),
        "/tasks": ok([{**task(), "projects": None}]),
    }
    items, _ = await fake.full()
    # Public in its workspace is not public: guests cannot open it.
    assert items["project:1"].access.mode is ItemAccessMode.restricted
    assert items["task:10"].access == ItemAccess.unknown()


async def test_a_new_access_mode_sends_every_task_again() -> None:
    fake = FakeAsana(projects=["1", "2"])
    fake.routes = {
        "/projects/1": ok(project("1", None)),
        "/projects/2": ok(project("2")),
        "/tasks": lambda request: ok(
            [task()] if "modified_since" not in request.url.params else []
        ),
    }
    items, cursor = await fake.full(page_size=1)
    assert items["task:10"].access.mode is ItemAccessMode.unknown
    fake.routes["/projects/1"] = ok(project("1", "private"))
    fake.requests.clear()
    changed, page = await fake.delta(cursor, page_size=1)
    assert changed["task:10"].item.access.mode is ItemAccessMode.restricted
    assert ["modified_since" in asked for asked in fake.asked("/tasks")] == [False, True]
    changed, _ = await fake.delta(page.next_cursor)
    assert set(changed) == {"project:1", "project:2"}


async def test_projects_kept_as_public_before_are_sent_again() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project("1", "public_to_workspace")), "/tasks": ok([task()])}
    _, cursor = await fake.full()
    cursor["modes"] = {"1": "public"}
    fake.requests.clear()
    changed, _ = await fake.delta(cursor)
    assert changed["task:10"].item.access.mode is ItemAccessMode.restricted
    assert "modified_since" not in fake.asked("/tasks")[0]


@pytest.mark.parametrize("page_size", [1, 100])
async def test_projects_of_two_workspaces_are_refused(page_size: int) -> None:
    fake = FakeAsana(projects=["1", "2"])
    fake.routes = {
        "/projects/1": ok(project("1", "public_to_workspace")),
        "/projects/2": ok(project("2", "public_to_workspace", workspace={"gid": "31"})),
        "/tasks": ok([]),
    }
    with pytest.raises(ConnectorContentError, match="belong to different workspaces"):
        await fake.full(page_size)


# -- what is gone ------------------------------------------------------------------------------------


async def test_a_deleted_project_leads_to_one_full_pass() -> None:
    fake = FakeAsana(projects=["1", "2"])
    fake.routes = {
        "/projects/1": ok(project("1")),
        "/projects/2": ok(project("2")),
        "/tasks": lambda request: ok(
            [task(request.url.params["project"] + "0", (request.url.params["project"],))]
        ),
    }
    _, cursor = await fake.full()
    del fake.routes["/projects/1"]
    page = await fake.delta_page(cursor)
    assert (page.full_pass_needed, page.items) == (True, [])
    items, cursor = await fake.full()
    assert set(items) == {"project:2", "task:20"}
    changed, page = await fake.delta(cursor)
    assert set(changed) == {"project:2", "task:20"} and not page.full_pass_needed
    # It comes back from the trash with all of its tasks.
    fake.routes["/projects/1"] = ok(project("1"))
    fake.requests.clear()
    changed, _ = await fake.delta(cursor)
    assert "task:10" in changed
    assert "modified_since" not in fake.asked("/tasks")[0]


async def test_only_deleted_projects_end_the_pass() -> None:
    items, cursor = await FakeAsana().full()
    assert items == {} and walker.is_between_runs(cursor)


async def test_a_project_without_access_stops_the_sync() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": error(403)}
    with pytest.raises(ConnectorPermissionError, match="open every chosen project"):
        await fake.full()


async def test_a_task_deleted_while_reading() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project()),
        "/tasks": ok([task("10"), task("11")]),
        "/tasks/10/stories": error(404),
    }
    items, cursor = await fake.full()
    assert set(items) == {"project:1", "task:11"}
    changed, _ = await fake.delta(cursor)
    assert changed["task:10"].is_deleted and not changed["task:11"].is_deleted
    # The task still exists, so the failed call was something else.
    fake.routes["/tasks/10"] = ok({"gid": "10"})
    with pytest.raises(ConnectorPermissionError):
        await fake.delta(cursor)


# -- places in lists -----------------------------------------------------------------------------------


async def test_an_expired_place_starts_the_project_over() -> None:
    expired = ["b"]

    def tasks(request: httpx.Request) -> httpx.Response:
        offset = request.url.params.get("offset")
        if offset in expired:
            expired.clear()
            return error(400)
        return ok([task("11")]) if offset else ok([task("10")], offset="b")

    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": tasks}
    items, _ = await fake.full()
    assert set(items) == {"project:1", "task:10", "task:11"}
    assert [asked.get("offset") for asked in fake.asked("/tasks")] == [None, "b", None, "b"]


async def test_old_section_headings_are_no_tasks() -> None:
    fake = FakeAsana()
    heading = task("12", resource_subtype="section")
    fake.routes = {"/projects/1": ok(project()), "/tasks": ok([heading, task()])}
    assert set((await fake.full())[0]) == {"project:1", "task:10"}


async def test_places_that_always_expire_end_the_run() -> None:
    fake = FakeAsana()
    fake.routes = {
        "/projects/1": ok(project()),
        "/tasks": lambda r: error(400) if "offset" in r.url.params else ok([task()], offset="b"),
    }
    with pytest.raises(ConnectorContentError, match="lost the place"):
        await fake.full()


async def test_a_refused_first_page_is_an_error() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": error(400)}
    with pytest.raises(ConnectorContentError, match="status 400"):
        await fake.full()


# -- settings ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("settings", "words"),
    [
        ({"projects": []}, "choose at least one"),
        ({"projects": "1"}, "choose at least one"),
        ({"projects": ["1/../2"]}, "choose it from the list"),
        ({"projects": [str(n) for n in range(501)]}, "At most 500"),
        ({"include_attachments": "yes"}, "on or off"),
    ],
)
async def test_bad_settings(settings: dict[str, Any], words: str) -> None:
    fake = FakeAsana(**settings)
    with pytest.raises(ConnectorContentError, match=words):
        await fake.full()
    assert fake.requests == []


async def test_changed_settings_need_a_full_pass() -> None:
    fake = FakeAsana()
    fake.routes = {"/projects/1": ok(project()), "/tasks": ok([task()])}
    _, cursor = await fake.full()
    half = (await fake.list_page({})).next_cursor
    fake.credential["include_attachments"] = False
    assert (await fake.delta_page(cursor)).full_pass_needed
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await fake.list_page(half)
    fake.requests.clear()
    await fake.full()
    assert fake.asked("/attachments") == []


async def test_a_job_for_one_source_reads_only_that_project() -> None:
    fake = FakeAsana(projects=["1", "2"])
    fake.routes = {"/projects/2": ok(project("2"))}
    page = await fake.list_page({}, source="2")
    assert [item.provider_item_id for item in page.items] == ["project:2"]
