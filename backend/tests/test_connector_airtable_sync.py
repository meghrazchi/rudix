"""Airtable: listings, interruptions, texts, files, and the people of a base."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.airtable import client, content, walker
from app.domains.connectors.providers.airtable.client import AirtableRefusedError
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.connector_simulation.providers.airtable import (
    DOCS,
    GROUP,
    NAME,
    NOTES,
    POLICIES,
    PRIVATE,
    PROJECTS,
    STAFF,
    TASKS,
    aid,
)
from tests.test_connector_airtable_fake import SOURCE, Account, refusal

EXPIRED = refusal("LIST_RECORDS_ITERATOR_NOT_AVAILABLE", 422)
DENIED = refusal("INVALID_PERMISSIONS_OR_MODEL_NOT_FOUND", 403)


# -- listing -----------------------------------------------------------------------------


async def test_everything_is_listed_once_with_stable_hashes() -> None:
    account = Account()
    found = await account.full()
    assert set(found) == set(account.service.expected)
    access = ItemAccess.restricted([AccessPrincipal.group(f"base:{PROJECTS}")])
    first = found[account.service.item(account.service.first)]
    assert first.access == access
    assert first.source_url == f"https://airtable.com/{PROJECTS}/{TASKS}/{account.service.first}"
    again = await account.full(page_size=1)
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in found.items()
    }


async def test_the_cursor_holds_ids_only() -> None:
    account = Account()
    page = await account.page({}, 1)
    assert [item.title for item in page.items] == ["Launch plan"]
    kept = json.dumps(page.next_cursor)
    assert set(page.next_cursor) == {"v", "pass", "settings", "bases", "tables", "files", "offset"}
    assert "Projects" not in kept and "example.test" not in kept


async def test_a_change_run_lists_again_and_asks_for_a_full_pass() -> None:
    account = Account()
    last = await account.page({}, 1)
    changes = await account.page(last.next_cursor, delta=True)
    assert len(changes.items) == 3, "it starts at the beginning, not in the middle"
    assert (changes.has_more, changes.full_pass_needed) == (True, False)
    while changes.has_more:
        changes = await account.page(changes.next_cursor, delta=True)
    assert changes.full_pass_needed


async def test_other_settings_start_again() -> None:
    account = Account()
    page = await account.page({}, 1)
    account.credential["include_comments"] = False
    again = await account.page(page.next_cursor, 1)
    assert again.items[0].title == page.items[0].title


async def test_one_source_is_one_base() -> None:
    account = Account()
    found = await account.full(source=STAFF)
    assert {item.title for item in found.values()} == {"Holidays alpha"}
    assert str(next(iter(found.values())).external_source_id) == SOURCE


async def test_a_base_that_is_no_longer_shared_is_left_out() -> None:
    account = Account()
    del account.service.bases[STAFF]
    assert not [item for item in await account.full() if STAFF in item]
    account.service.bases[PROJECTS]["level"] = "permissionSetOnly"
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await account.page({})
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await Account(base_ids=[PRIVATE]).page({})


async def test_bases_come_in_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    account.service.paging.cap = 1
    assert len(await account.full(page_size=1)) == len(account.service.expected)
    monkeypatch.setattr(walker, "MAX_BASE_PAGES", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="too many"):
        await account.page({})


async def test_switched_off_parts_are_not_asked_for() -> None:
    account = Account(include_comments=False, include_files=False)
    found = await account.full()
    assert {item_id.split(":")[0] for item_id in found} == {"record"}
    assert all("recordMetadata" not in call.json for call in account.calls if call.json)
    account.credential["connection_scope"] = "two"  # nothing is remembered from the listing
    assert "page two" not in await account.text(account.service.item(account.service.third))
    assert "_comments" not in account.names()


async def test_an_expired_position_starts_the_table_again() -> None:
    account = Account()
    first = await account.page({}, 1)
    account.instead["records"] = [EXPIRED]
    second = await account.page(first.next_cursor, 1)
    assert [item.title for item in second.items] == ["Launch plan"]
    assert second.next_cursor["restarts"] == 1
    found = await account.full(1, cursor=second.next_cursor)
    assert {*found, second.items[0].provider_item_id} == set(account.service.expected)


async def test_a_table_is_not_started_again_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    account.instead["records"] = [EXPIRED]
    with pytest.raises(ConnectorProviderUnavailableError, match="to its end"):
        await account.page({}, 1)
    monkeypatch.setattr(walker, "MAX_RESTARTS", 0)
    page = await account.page({}, 1)
    account.instead["records"] = [EXPIRED]
    with pytest.raises(ConnectorProviderUnavailableError, match="to its end"):
        await account.page(page.next_cursor, 1)


async def test_a_page_that_is_too_large_is_read_in_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    large = httpx.Response(200, content=b" " * 100_000)
    monkeypatch.setattr(client, "MAX_ANSWER_BYTES", 50_000)
    account.instead["records"] = [large, large]
    assert set(await account.full(4)) == set(account.service.expected)
    sizes = [call.json["pageSize"] for call in account.calls if call.json]
    assert sizes == [4, 2, 1, 1, 1, 1, 4, 4, 4]
    account.instead["records"] = [large]
    with pytest.raises(AirtableRefusedError, match="too large"):
        await account.page({}, 1)


async def test_a_repeated_position_is_an_error() -> None:
    account = Account()
    page = await account.page({}, 1)
    account.service.paging.quirk = "endless"
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await account.page(page.next_cursor, 1)


async def test_a_table_deleted_during_the_pass_is_skipped() -> None:
    account = Account()
    page = await account.page({}, 1)
    account.service.bases[PROJECTS]["tables"] = [NOTES]
    rest = await account.full(cursor=page.next_cursor)
    assert {item.title for item in rest.values()} == {"Spring alpha", "Holidays alpha"}


async def test_a_field_deleted_during_the_pass_is_not_asked_for_again() -> None:
    account = Account()
    page = await account.page({}, 1)
    fields = account.service.tables[TASKS]["fields"]
    account.service.tables[TASKS]["fields"] = [f for f in fields if f["name"] != "Status"]
    rest = await account.full(cursor=page.next_cursor)
    assert account.service.item(account.service.second) in rest


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (DENIED, ConnectorPermissionError),
        (refusal("NOT_FOUND", 404), AirtableRefusedError),
        (refusal("INVALID_REQUEST_UNKNOWN", 422), AirtableRefusedError),
    ],
)
async def test_a_real_refusal_ends_the_run(answer: Any, error: type[Exception]) -> None:
    account = Account()
    account.instead["records"] = [answer]
    with pytest.raises(error):
        await account.page({})


async def test_bases_and_tables_without_anything_to_read() -> None:
    account = Account()
    account.service.bases[PROJECTS]["tables"] = []
    picture_only = {"id": aid("fld", 60), "name": "Picture", "type": "multipleAttachments"}
    account.service.tables[POLICIES]["fields"] = [picture_only]
    assert await account.full() == {}
    account = Account()
    account.service.tables[NOTES]["fields"] = [{**picture_only, "type": "button"}]
    assert not [item for item in await account.full() if NOTES in item]


async def test_many_quiet_tables_still_move_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "MAX_STEPS", 1)
    account = Account()
    page = await account.page({})
    assert (page.items, page.has_more) == ([], True)
    assert set(await account.full(cursor=page.next_cursor)) == set(account.service.expected)


async def test_a_base_without_its_collaborators_is_unknown() -> None:
    account = Account()
    account.twist["about"] = lambda body: body.pop("groupCollaborators")
    assert {item.access for item in (await account.full()).values()} == {ItemAccess.unknown()}
    assert await account.members(f"base:{PROJECTS}") == {}


async def test_an_incomplete_answer_concludes_nothing() -> None:
    for route, broken in {
        "records": lambda body: body.pop("records"),
        "bases": lambda body: body.pop("bases"),
        "schema": lambda body: body.pop("tables"),
    }.items():
        account = Account()
        account.twist[route] = broken
        with pytest.raises(ConnectorProviderUnavailableError, match="no list"):
            await account.page({})
    for lost in ("id", "fields"):
        account = Account()
        account.twist["records"] = lambda body, name=lost: body["records"][0].pop(name)
        with pytest.raises(ConnectorProviderUnavailableError, match="left out"):
            await account.page({})


# -- texts and files ---------------------------------------------------------------------


async def test_listed_texts_are_not_read_again() -> None:
    account = Account()
    await account.page({})
    count = len(account.calls)
    first = account.service.item(account.service.first)
    text = await account.text(first)
    assert len(account.calls) == count
    assert text.startswith("Launch plan\n\nBase: Projects alpha\nTable: Tasks\n")
    assert await account.text(first) == text, "read again, it is the same text"
    assert account.names()[count:] == ["one_record", "comments"]
    second = account.service.item(account.service.second)
    account.credential["connection_scope"] = "two"
    count = len(account.calls)
    await account.text(second)
    assert len(account.calls) == count + 4, "another connection has its own memory"


async def test_very_long_texts_are_not_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "_REMEMBERED_CHARS", 5)
    account = Account()
    await account.page({})
    await account.text(account.service.item(account.service.first))
    assert account.names()[-2:] == ["one_record", "comments"]


async def test_a_text_that_is_not_remembered_replaces_the_one_that_was(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = Account()
    second, first = account.service.second, account.service.item(account.service.first)
    item = account.service.item(second)
    await account.page({})
    account.service._comment(second, "A late remark")
    await account.page({})
    assert "A late remark" in await account.text(item)
    await account.page({})
    monkeypatch.setattr(walker, "_REMEMBERED_CHARS", 5)
    await account.page({})
    count = len(account.calls)
    await account.text(first)
    assert account.names()[count:] == ["one_record", "comments"]


async def test_comments_change_the_document_and_come_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = Account()
    third = account.service.item(account.service.third)
    before = (await account.full())[third].content_hash
    account.service._comment(account.service.third, "Later")
    assert (await account.full())[third].content_hash != before
    account.service.paging.cap = 1
    text = await account.text(third)
    assert text.index("@Olga Please check page two") < text.index("@Olga Later")
    monkeypatch.setattr(content, "MAX_COMMENT_PAGES", 1)
    text = await account.text(third)
    assert "Later" in text and "page two" not in text, "the newest are kept"


async def test_text_that_is_gone_or_was_never_there() -> None:
    account = Account()
    first = account.service.item(account.service.first)
    assert await account.download("folder:1") is None
    assert await account.download(f"record:{PROJECTS}:{TASKS}:../../meta") is None
    with pytest.raises(ConnectorContentError, match="no longer chosen"):
        await account.download(first.replace(PROJECTS, PRIVATE))
    with pytest.raises(ConnectorContentError, match="table no longer"):
        await account.download(first.replace(TASKS, aid("tbl", 77)))
    empty = next(r for r, e in account.service.records.items() if not e["fields"])
    with pytest.raises(ConnectorContentError, match="empty"):
        await account.download(account.service.item(empty))
    del account.service.records[account.service.first]
    with pytest.raises(ConnectorContentError, match="cannot be read") as caught:
        await account.download(first)
    assert account.service.first not in str(caught.value)


async def test_files_are_read_without_the_token() -> None:
    account = Account()
    file_id = next(item for item in account.service.expected if item.startswith("file:"))
    assert await account.download(file_id) == (b"Paragraph one alpha", "Contract.txt", "text/plain")
    assert account.calls[-1].host == "v5.airtableusercontent.com"
    assert "placeholder" not in account.calls[-1].everything()
    account.credential["file_types"] = ["pdf"]
    assert await account.download(file_id) is None
    account.credential["file_types"] = ["txt"]
    account.twist["one_record"] = lambda body: body["fields"][DOCS][0].update(
        url="https://airtableusercontent.com.evil.test/x"
    )
    with pytest.raises(ConnectorContentError, match="unexpected address"):
        await account.download(file_id)
    account.twist["one_record"] = lambda body: body["fields"].pop(DOCS)
    with pytest.raises(ConnectorContentError, match="file no longer"):
        await account.download(file_id)


async def test_a_file_larger_than_it_said_is_left_out() -> None:
    account = Account(max_file_size_mb=1)
    file_id = next(item for item in account.service.expected if item.startswith("file:"))
    account.instead["download"] = [httpx.Response(200, content=b"x" * (1024 * 1024 + 1))]
    assert await account.download(file_id) is None


async def test_removed_and_renamed_records_show_in_the_next_listing() -> None:
    account = Account()
    before = await account.full()
    account.service.delete()
    account.service.records[account.service.first]["fields"][NAME] = "New name"
    after = await account.full()
    assert len(before) - len(after) == 2, "the record and its file"
    assert after[account.service.item(account.service.first)].title == "New name"


# -- people --------------------------------------------------------------------------------


async def test_people_of_a_base() -> None:
    account = Account()
    projects, staff = f"base:{PROJECTS}", f"base:{STAFF}"
    olga, ben = "olga@alpha.example.test", "ben@alpha.example.test"
    found = await account.members(projects, staff, "base:nonsense", "team:1")
    assert found == {projects: {olga, ben}, staff: {olga, "cora@alpha.example.test"}}
    account.service.group_scope = True
    account.service.people[STAFF]["groupCollaborators"] = account.service.people[PROJECTS][
        "groupCollaborators"
    ]
    account.calls.clear()
    found = await account.members(projects, staff)
    assert "gina@alpha.example.test" in found[projects] & found[staff]
    assert account.names().count("group") == 1


async def test_groups_that_cannot_be_read() -> None:
    account = Account()
    projects = f"base:{PROJECTS}"
    account.instead["about"] = [DENIED]
    assert await account.members(projects) == {}, "the stored people stay for now"
    account.instead["about"] = [refusal("NOT_FOUND", 404)]
    assert await account.members(projects) == {projects: set()}
    account.instead["group"] = [httpx.Response(200, json={"id": GROUP})]
    with pytest.raises(ConnectorProviderUnavailableError, match="group members"):
        await account.members(projects)
    account.instead["group"] = [refusal("SERVER", 500)]
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.members(projects)


# -- choices -------------------------------------------------------------------------------


async def test_bases_to_choose_from() -> None:
    account = Account()
    page = await account.adapter.discover_sources(decrypted_credential=account.credential)
    assert [s.provider_source_id for s in page.sources] == [PROJECTS, STAFF], "no interface only"
    assert page.next_cursor is None
    account.service.paging.cap = 1
    page = await account.adapter.discover_sources(
        decrypted_credential=account.credential, query=" staff"
    )
    assert page.sources == [] and page.next_cursor
    page = await account.adapter.discover_sources(
        decrypted_credential=account.credential, query=" staff", cursor=page.next_cursor
    )
    assert [source.name for source in page.sources] == ["Staff alpha"]
