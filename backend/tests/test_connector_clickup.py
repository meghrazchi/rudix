"""ClickUp: settings, the full pass, changes, access, and what is really gone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from app.domains.connectors.providers.clickup.access import people
from app.domains.connectors.providers.clickup.adapter import ClickUpAdapter
from app.domains.connectors.providers.clickup.config import ClickUpSettings
from app.domains.connectors.providers.clickup.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.clickup.registration import REGISTRATION
from app.domains.connectors.providers.clickup.walker import full_pass_is_due
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    Download,
)
from tests.test_connector_clickup_support import CONNECTION, ORG, Fake, ok

GROUP = "members:9001"


def _readers(access: ItemAccess | None) -> set[str]:
    assert access is not None and access.mode is ItemAccessMode.restricted
    return {reader.email or reader.provider_id for reader in access.readers}


def _mail(*names: str) -> set[str]:
    return {f"{name}@alpha.example.test" for name in names}


def test_registration_and_plugin() -> None:
    assert PROVIDER_KEY == REGISTRATION.key == "clickup"
    assert isinstance(ADAPTER, ClickUpAdapter) and ADAPTER.listing_may_omit
    assert REGISTRATION.oauth is not None and REGISTRATION.oauth.default_scopes == ()
    assert REGISTRATION.config_schema["properties"]["include_docs"]["default"] is False


@pytest.mark.parametrize(
    ("config", "message"),
    [
        ({}, "No ClickUp Space"),
        ({"spaces": "1:2"}, "No ClickUp Space"),
        ({"spaces": [f"1:{n}" for n in range(41)]}, "At most"),
        ({"spaces": ["12"]}, "not valid"),
        ({"spaces": ["1:2/../3"]}, "not valid"),
        ({"spaces": ["1:2", "3:4"]}, "one ClickUp Workspace only"),
        ({"spaces": ["1:2"], "include_docs": "yes"}, "on or off"),
    ],
)
def test_bad_settings_are_refused(config: dict[str, Any], message: str) -> None:
    with pytest.raises(ConnectorContentError, match=message):
        ClickUpSettings.load(config, None)


def test_settings_of_one_source_and_their_fingerprint() -> None:
    one = ClickUpSettings.load({"spaces": ["1:2", "1:3"]}, "1:3")
    assert (one.workspace, one.spaces, one.include_docs) == ("1", ("3",), False)
    both = ClickUpSettings.load({"spaces": ["1:3", "1:2"]}, None)
    assert both.spaces == ("2", "3") and both.fingerprint() != one.fingerprint()


async def test_adapter_contract() -> None:
    fake = Fake()
    await run_adapter_contract_suite(
        fake.adapter, organization_id=ORG, connection_id=CONNECTION, credential=fake.credential
    )


async def test_full_pass_reads_the_chosen_spaces_only() -> None:
    fake = Fake()
    found, _ = await fake.full()
    assert set(found) == set(fake.service.expected)
    again, _ = await fake.full()
    assert {k: v.content_hash for k, v in found.items()} == {
        k: v.content_hash for k, v in again.items()
    }
    text = (await fake.download(f"task:{fake.service.first}"))[0].decode()
    assert "It smokes" in text and "Hurry please alpha" in text
    assert "Secret list name" not in text
    asked = next(r for r in fake.requests if r.url.path.endswith("/9001/task"))
    assert asked.url.params.get_list("space_ids[]") == ["111", "222"]
    assert asked.url.params["include_closed"] == "true"


async def test_who_may_read() -> None:
    fake = Fake()
    found, _ = await fake.full()
    open_task = found[f"task:{fake.service.first}"].access
    # Not private: the full members, who are named by the group, and never "everyone".
    assert _readers(open_task) == {GROUP}
    assert _readers(found[f"task:{fake.service.second}"].access) == _mail("olga", "vera", "gina")
    pages = [item for key, item in found.items() if key.startswith("page:")]
    assert pages and all(p.access == ItemAccess.unknown() for p in pages)
    groups = await fake.adapter.fetch_group_members(
        group_ids=[GROUP, "members:404", "other:1", "members:../x"],
        decrypted_credential=fake.credential,
    )
    by_id = {group.group_id: {m.email for m in group.members} for group in groups}
    # No guest and no limited member.
    assert by_id == {GROUP: _mail("olga", "vera", "tim"), "members:404": set()}


def test_who_is_a_full_member() -> None:
    def member(number: int, **user: Any) -> dict[str, Any]:
        return {"user": {"id": number, "email": f"p{number}@example.test", **user}}

    known = people(
        [
            member(1, role=3, date_joined="1"),
            member(2, role=3, custom_role={"id": 1}),
            member(3, role=4),
            member(4, role=3, role_subtype=100),
            member(5),
            {"user": {"email": "no id"}},
            "nonsense",
        ]
    )
    assert [p.id for p in known.values() if p.full] == ["1"]
    assert known["5"].full is None
    # An address only after the invitation was accepted.
    assert known["1"].email == "p1@example.test" and known["2"].email is None
    assert people(None) == {}


async def test_group_without_roles_is_left_out() -> None:
    fake = Fake()
    team = {"id": "9001", "name": "A", "members": [{"user": {"id": 1}}]}
    fake.replies["/api/v2/team"] = ok({"teams": [team]})
    assert (
        await fake.adapter.fetch_group_members(
            group_ids=[GROUP], decrypted_credential=fake.credential
        )
        == []
    )


@pytest.mark.parametrize(
    ("ending", "body"),
    [
        ("/effective", {"data": {}}),
        ("/effective", {"data": {"effective_private": False}}),
        ("/effective", {"data": []}),
        ("/effective/entries", {"data": None, "next_cursor": ""}),
        ("/effective/entries", {"data": []}),
        ("/effective/entries", {"data": [{"kind": "user"}], "next_cursor": ""}),
        ("/effective/entries", {"data": ["x"], "next_cursor": ""}),
        # The same page again and again.
        ("/effective/entries", {"data": [], "next_cursor": "again"}),
    ],
)
async def test_privacy_that_is_not_told_is_unknown(ending: str, body: Any) -> None:
    fake = Fake()
    fake.service.entries[fake.service.first] = [4]
    path = f"/task/{fake.service.first}/acls{ending}"
    fake.replies[path] = ok(body)
    found, _ = await fake.full()
    assert found[f"task:{fake.service.first}"].access == ItemAccess.unknown()


@pytest.mark.parametrize("status", [403, 404])
async def test_privacy_that_is_refused_is_unknown(status: int) -> None:
    fake = Fake()
    fake.replies["/effective"] = ok({}).__class__(status, json={})
    found, _ = await fake.full()
    assert found[f"task:{fake.service.first}"].access == ItemAccess.unknown()


async def test_too_many_entries_are_unknown(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = Fake()
    monkeypatch.setattr("app.domains.connectors.providers.clickup.api.MAX_ACL_PAGES", 1)
    found, _ = await fake.full()
    assert found[f"task:{fake.service.second}"].access == ItemAccess.unknown()


async def test_changes_and_quiet_runs() -> None:
    fake = Fake()
    found, cursor = await fake.full()
    quiet, cursor = await fake.changes(cursor)
    # The overlap repeats nothing that was written long before the run.
    assert quiet == {}
    assert fake.requests[-1].url.path.endswith("/pages")
    fake.service.edit()
    changed, _ = await fake.changes(cursor)
    item = f"task:{fake.service.first}"
    assert set(changed) >= {item} and changed[item].content_hash != found[item].content_hash
    assert any("date_updated_gt" in request.url.params for request in fake.requests)


async def test_a_changed_page_arrives() -> None:
    fake = Fake()
    _, cursor = await fake.full()
    page = fake.service.docs_held["d-1"]["pages"][0]
    page.update(content="new rules", date_edited=str(int(fake.service.tick().timestamp() * 1000)))
    changed, _ = await fake.changes(cursor)
    assert f"page:d-1:{page['id']}" in changed


async def test_what_needs_a_full_pass() -> None:
    fake = Fake()
    _, cursor = await fake.full()
    fake.credential["include_docs"] = False
    assert (await fake.delta(cursor)).full_pass_needed
    fake.credential["include_docs"] = True
    fake.replies["/9001/space"] = ok({"spaces": [{"id": "111"}]})
    assert (await fake.delta(cursor)).full_pass_needed


async def test_settings_changed_during_a_full_pass() -> None:
    fake = Fake()
    first = await fake.page({})
    assert first.next_cursor is not None
    fake.credential["include_attachments"] = False
    with pytest.raises(ConnectorContentError, match="changed during the sync"):
        await fake.page(first.next_cursor)


async def test_no_docs_and_no_files_when_switched_off() -> None:
    fake = Fake()
    fake.credential.update(include_docs=False, include_attachments=False)
    found, _ = await fake.full()
    assert all(key.startswith("task:") for key in found)
    assert not any("docs" in path for path in fake.paths())


async def test_nothing_is_removed_when_no_space_opens() -> None:
    fake = Fake()
    fake.replies["/9001/space"] = ok({"spaces": []})
    with pytest.raises(ConnectorPermissionError):
        await fake.page({})
    with pytest.raises(ConnectorPermissionError):
        await fake.gone(f"task:{fake.service.first}")


async def test_what_is_gone() -> None:
    fake = Fake()
    found, _ = await fake.full()
    service = fake.service
    assert await fake.gone(*found) == set()
    assert await fake.gone("unknown:1", "task:a/b") == set()
    file = next(key for key in found if key.startswith("file:"))
    page = next(key for key in found if key.startswith("page:d-1:"))
    other = next(key for key in found if key.startswith("page:d-2:"))
    service.attachments[service.first][0]["deleted"] = True
    service.tasks[service.second]["archived"] = True
    service.docs_held["d-1"]["doc"]["archived"] = True
    service.docs_held["d-2"]["pages"][0]["deleted"] = True
    assert await fake.gone(file, f"task:{service.second}", page, other, "task:nothing") == {
        file,
        f"task:{service.second}",
        page,
        other,
        "task:nothing",
    }
    assert await fake.gone("page:missing:p", "page:d-2:missing") == {
        "page:missing:p",
        "page:d-2:missing",
    }
    service.tasks[service.first]["space"] = {"id": "333"}
    assert await fake.gone(f"task:{service.first}") == {f"task:{service.first}"}
    fake.credential.update(include_docs=False)
    assert await fake.gone(page) == {page}
    fake.credential.update(include_attachments=False)
    service.tasks[service.first]["space"] = {"id": "111"}
    assert await fake.gone(file) == {file}


async def test_downloads_after_a_restart_carry_the_readers() -> None:
    fake = Fake()
    found, _ = await fake.full()
    fake.adapter = ClickUpAdapter(transport=fake.adapter._transport)
    for item_id in found:
        content = await fake.download(item_id)
        assert content[0]
        if item_id.startswith("page:"):
            assert not isinstance(content, Download)
        else:
            assert isinstance(content, Download)
            assert content.access == found[item_id].access
    assert await fake.download("folder:1") is None


async def test_what_cannot_be_downloaded() -> None:
    fake = Fake()
    service = fake.service
    with pytest.raises(ConnectorContentError, match="no longer on its task"):
        await fake.download(f"file:{service.first}:other")
    with pytest.raises(ConnectorContentError, match="can no longer be read"):
        await fake.download("task:nothing")
    service.tasks[service.first]["space"] = {"id": "333"}
    with pytest.raises(ConnectorContentError, match="chosen Space"):
        await fake.download(f"task:{service.first}")


async def test_a_task_that_goes_away_while_it_is_read() -> None:
    fake = Fake()
    service = fake.service
    missing = ok({}).__class__(404, json={})
    fake.replies[f"/task/{service.first}/comment"] = missing
    fake.replies[f"/task/{service.first}"] = missing
    found, _ = await fake.full()
    assert f"task:{service.first}" not in found and f"task:{service.second}" in found
    # A refusal of the comments alone proves nothing.
    del fake.replies[f"/task/{service.first}"]
    with pytest.raises(ConnectorPermissionError):
        await fake.full()


async def test_docs_that_cannot_be_read_are_left_out() -> None:
    fake = Fake()
    fake.replies["/docs/d-1/pages"] = ok({}).__class__(403, json={})
    found, _ = await fake.full()
    assert not any(key.startswith("page:d-1:") for key in found)
    assert any(key.startswith("page:d-2:") for key in found)


@pytest.mark.parametrize(
    "body",
    [
        {"pages": []},
        [{"name": "no id"}],
    ],
)
async def test_doc_pages_of_the_wrong_form(body: Any) -> None:
    fake = Fake()
    fake.replies["/docs/d-1/pages"] = ok(body)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_nested_deleted_and_folder_pages() -> None:
    fake = Fake()
    service = fake.service
    child = {"id": "p-child", "name": "Child", "content": "inside"}
    removed = {"id": "p-removed", "name": "Old", "deleted": True}
    service.docs_held["d-1"]["pages"][0]["pages"] = [child, removed]
    # A Doc on a Folder, and one on a List inside it; Lists may come as plain ids.
    service.docs_held["d-2"]["doc"]["parent"] = {"id": "501", "type": 5}
    fake.replies["/111/folder"] = ok({"folders": [{"id": "501", "lists": ["602"]}]})
    found, _ = await fake.full()
    assert "page:d-1:p-child" in found and "page:d-1:p-removed" not in found
    assert any(key.startswith("page:d-2:") for key in found)


@pytest.mark.parametrize("cursor", [7, "same"])
async def test_a_list_of_docs_that_does_not_move(cursor: Any) -> None:
    fake = Fake()
    fake.replies["/9001/docs"] = ok({"docs": [], "next_cursor": cursor})
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_more_than_one_page_of_docs_and_a_full_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = Fake()
    docs = [held["doc"] for held in fake.service.docs_held.values()]

    def listing(request: Any) -> Any:
        if "cursor" in request.url.params:
            return ok({"docs": docs[1:], "next_cursor": ""})
        return ok({"docs": docs[:1], "next_cursor": "two"})

    fake.replies["/9001/docs"] = listing
    monkeypatch.setattr("app.domains.connectors.providers.clickup.walker.CALL_BUDGET", 1)
    found, _ = await fake.full()
    assert set(found) == set(fake.service.expected)


@pytest.mark.parametrize("last", [False, None])
async def test_a_task_list_that_does_not_end(last: bool | None) -> None:
    fake = Fake()
    body: dict[str, Any] = {"tasks": []}
    if last is False:
        body["last_page"] = False
        fake.replies["/9001/task"] = ok(body)
        with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
            await fake.full()
    else:
        # Without the flag an empty page is the end.
        fake.replies["/9001/task"] = ok(body)
        found, _ = await fake.full()
        assert all(key.startswith("page:") for key in found)


async def test_the_same_tasks_again_stop_the_run() -> None:
    fake = Fake()
    rows = [fake.service.tasks[fake.service.first]]
    fake.replies["/9001/task"] = ok({"tasks": rows, "last_page": False})
    with pytest.raises(ConnectorProviderUnavailableError, match="same tasks"):
        await fake.full()


async def test_archived_tasks_and_files_that_cannot_be_read_are_left_out() -> None:
    fake = Fake()
    service = fake.service
    service.add_odd()
    service.tasks[service.second]["archived"] = True
    found, _ = await fake.full()
    assert f"task:{service.second}" not in found
    titles = {item.title for key, item in found.items() if key.startswith("file:")}
    assert titles == {"Plan.txt", "Away.txt", "Locked.txt"}


@pytest.mark.parametrize(
    ("tasks", "hours"),
    [(0, 24), (9_000, 24), (9_001, 72), (27_000, 72), (27_001, 168), (10**7, 168)],
)
def test_how_often_everything_is_read(tasks: int, hours: int) -> None:
    now = datetime(2027, 1, 10, tzinfo=UTC)

    def due(age: timedelta) -> bool:
        full_at = int((now - age).timestamp() * 1000)
        return full_pass_is_due({"full_at": full_at, "tasks": tasks}, now)

    assert due(timedelta(hours=hours))
    assert not due(timedelta(hours=hours) - timedelta(seconds=1))


async def test_a_delta_asks_for_a_full_pass_after_a_day() -> None:
    fake = Fake()
    clock = [datetime.now(UTC)]
    fake.adapter = ClickUpAdapter(transport=fake.adapter._transport, now=lambda: clock[0])
    found, cursor = await fake.full()
    # Every task of the chosen Spaces was counted, and nothing else.
    assert cursor["tasks"] == sum(key.startswith("task:") for key in found)
    full_at = cursor["full_at"]
    clock[0] += timedelta(hours=23)
    _, cursor = await fake.changes(cursor)
    # A delta neither counts anew nor moves the time of the last full pass.
    assert (cursor["full_at"], cursor["tasks"]) == (full_at, 4)
    clock[0] += timedelta(hours=1)
    # The simulated ClickUp is at the same time as the connector.
    fake.service.now = clock[0]
    fake.service.edit()
    pages = [await fake.delta(cursor)]
    while pages[-1].has_more:
        assert pages[-1].next_cursor is not None
        pages.append(await fake.delta(pages[-1].next_cursor))
    # Asked for on the last page only, which still carries its changes.
    assert [page.full_pass_needed for page in pages] == [False] * (len(pages) - 1) + [True]
    assert any(page.items for page in pages)


async def test_two_workspaces_are_refused_before_any_call() -> None:
    fake = Fake()
    fake.credential["spaces"] = ["9001:111", "9002:999"]
    with pytest.raises(ConnectorContentError, match="one ClickUp Workspace only"):
        await fake.page({})
    assert fake.requests == []
