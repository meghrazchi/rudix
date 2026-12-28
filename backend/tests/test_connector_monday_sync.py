"""monday.com: full passes, changes, interruptions, and limits."""

from __future__ import annotations

import json
from datetime import timedelta
from typing import Any

import pytest

from app.domains.connectors.providers.monday import full_pass, reader
from app.domains.connectors.providers.monday.client import MondayRefusedError, MondayTooHeavyError
from app.domains.connectors.providers.monday.full_pass import now
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.connector_simulation.providers.monday import CONCEPT, DEALS, HANDBOOK, ROADMAP, SECRET
from tests.connector_simulation.service import iso
from tests.test_connector_monday_fake import Account, refusal

HEAVY = "maxComplexityExceeded"


# -- full pass ---------------------------------------------------------------------------


async def test_a_full_pass_reads_everything_once() -> None:
    account = Account()
    found, cursor = await account.full()
    assert set(found) == set(account.service.expected)
    assert account.names() == ["Kinds", *["BoardItems"] * 3, "Docs"]
    assert set(cursor) == {"phase", "started_at", "sigs", "files", "doc_sigs"}
    assert set(cursor["sigs"]) == {ROADMAP, DEALS, HANDBOOK}
    kept = json.dumps(cursor)
    assert "alpha" not in kept and "example.test" not in kept, "no text or people in a cursor"
    again, _ = await account.full()
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in found.items()
    }


async def test_listed_texts_are_not_read_again() -> None:
    account = Account()
    await account.page({})
    count = len(account.calls)
    first = f"item:{account.service.first}"
    text = await account.text(first)
    assert len(account.calls) == count
    assert await account.text(first) == text, "the memory is empty now, the text is read again"
    assert account.names()[count:] == ["Items"]
    account.credential["connection_scope"] = "two"
    await account.text(f"item:{account.service.second}")
    assert len(account.calls) == count + 2, "another connection has its own memory"


async def test_very_long_texts_are_not_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    await account.page({})  # remembered, and the next listing must not leave it behind
    monkeypatch.setattr(reader, "_REMEMBERED_TEXT", 5)
    await account.page({})
    await account.text(f"item:{account.service.first}")
    assert account.names()[-1] == "Items"


async def test_switched_off_parts_are_not_asked_for() -> None:
    account = Account(include_updates=False, include_docs=False, include_files=False)
    found, _ = await account.full()
    assert {item_id.split(":")[0] for item_id in found} == {"item"}
    assert "Signed today" not in await account.text(f"item:{account.service.contract}")
    asked = account.variables("BoardItems")[0]
    assert [asked[name] for name in ("updates", "docs", "files")] == [False] * 3


async def test_a_chosen_doc_is_synced() -> None:
    found, _ = await Account(board_ids=[CONCEPT], include_docs=False).full()
    assert set(found) == {f"doc:{CONCEPT}"}
    assert found[f"doc:{CONCEPT}"].access.readers[0].email == "ann@alpha.example.test"


async def test_a_missing_board_stops_the_run() -> None:
    account = Account(board_ids=[ROADMAP, "4040"])
    with pytest.raises(ConnectorPermissionError, match="missing"):
        await account.page({})
    account = Account()
    account.twist["BoardItems"] = lambda data: data.update(boards=[])
    with pytest.raises(ConnectorPermissionError, match="missing"):
        await account.page({})
    account = Account()
    account.service.boards[DEALS]["type"] = "custom_object"
    with pytest.raises(ConnectorPermissionError, match="no board or doc"):
        await account.page({})


async def test_archived_boards_and_docs_are_left_out() -> None:
    account = Account()
    account.service.boards[DEALS]["state"] = "archived"
    account.service.boards[CONCEPT]["state"] = "deleted"
    found, _ = await account.full()
    assert f"item:{account.service.contract}" not in found and f"doc:{CONCEPT}" not in found
    # The board goes to the archive right after the first look.
    account.twist["BoardItems"] = lambda data: data["boards"][0].update(state="archived")
    assert (await account.full())[0] == {}


async def test_a_doc_without_readers_is_unknown() -> None:
    account = Account()
    account.twist["Docs"] = lambda data: data.update(boards=[])
    found, _ = await account.full()
    assert found[f"doc:{CONCEPT}"].access == ItemAccess.unknown()


async def test_subitems_are_part_of_their_item() -> None:
    account = Account()
    sub = account.service._item(ROADMAP, "Sub", "of the first")
    account.service.items[sub]["parent_item"] = {"id": account.service.first}
    found, cursor = await account.full()
    assert f"item:{sub}" not in found
    account.service._touch(sub)
    changes, _ = await account.delta(cursor)
    assert changes[f"item:{sub}"].is_deleted
    assert changes[f"item:{account.service.first}"].item is not None


async def test_an_expired_cursor_starts_the_board_again() -> None:
    account = Account()
    first = await account.page({}, 1)
    assert first.next_cursor["cursor"]
    account.instead["MoreItems"] = [refusal("CursorExpiredError", status_code=400)]
    second = await account.page(first.next_cursor, 1)
    assert [item.title for item in second.items] == ["Launch plan alpha"]
    assert second.next_cursor["restarts"] == 1
    found, cursor = await account.full(second.next_cursor, 1)
    assert {*found, second.items[0].provider_item_id} == set(account.service.expected)
    assert "restarts" not in cursor


async def test_a_board_is_not_started_again_forever(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(full_pass, "MAX_RESTARTS", 0)
    account = Account()
    first = await account.page({}, 1)
    account.instead["MoreItems"] = [refusal("CursorExpiredError")]
    with pytest.raises(ConnectorProviderUnavailableError, match="to its end"):
        await account.page(first.next_cursor, 1)
    account.instead["BoardItems"] = [refusal("InvalidArgumentException")]
    with pytest.raises(MondayRefusedError):
        await account.page({})


async def test_a_heavy_page_is_asked_for_in_smaller_parts() -> None:
    account = Account()
    account.instead["BoardItems"] = [refusal(HEAVY), refusal(HEAVY)]
    page = await account.page({}, 8)
    assert [given["limit"] for given in account.variables("BoardItems")] == [8, 4, 2]
    assert page.next_cursor["limit"] == 2
    found, _ = await account.full(page.next_cursor)
    assert f"item:{account.service.third}" in found
    account.instead["BoardItems"] = [refusal(HEAVY)] * 2
    with pytest.raises(MondayTooHeavyError):
        await account.page({}, 2)


@pytest.mark.parametrize(
    "change",
    [
        {"items_page": None},
        {"items_page": {"items": []}},
        {"items_page": {"cursor": None, "items": None}},
        {"items_page": {"cursor": None, "items": [None]}},
        {"items_page": {"cursor": 5, "items": []}},
    ],
)
async def test_an_incomplete_list_is_not_the_end(change: dict[str, Any]) -> None:
    account = Account()
    account.twist["BoardItems"] = lambda data: data["boards"][0].update(change)
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.page({})


async def test_the_same_page_again_is_noticed() -> None:
    account = Account()
    account.service.paging.quirk = "endless"
    first = await account.page({}, 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="same page"):
        await account.page(first.next_cursor, 1)


async def test_the_board_is_read_again_when_the_memory_is_gone() -> None:
    account = Account()
    first = await account.page({}, 1)
    account.adapter._memory = reader.Memory()
    second = await account.page(first.next_cursor, 1)
    assert second.items[0].access == first.items[0].access
    assert "Board" in account.names()


async def test_all_comments_of_an_item(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    service = account.service
    for one in range(130):
        service.comment(service.third, f"comment number {one}.", service.early())
    await account.full()
    text = await account.text(f"item:{service.third}")
    assert "number 0." in text and "number 129." in text
    assert [given["page"] for given in account.variables("ItemUpdates")] == [1, 2]
    monkeypatch.setattr(reader, "MAX_UPDATE_PAGES", 1)
    text = await account.text(f"item:{service.third}")
    assert "number 129." in text and "number 0." not in text, "the newest ones win"


# -- changes -----------------------------------------------------------------------------


async def test_nothing_changed() -> None:
    account = Account()
    _, cursor = await account.full()
    account.calls.clear()
    changes, last = await account.delta(cursor)
    assert changes == {} and not last.full_pass_needed
    assert set(last.next_cursor) == set(cursor)
    assert account.names() == ["Kinds", *["Changes"] * 3, "Docs"]


async def test_changes_are_found() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    service.edit()
    changes, last = await account.delta(cursor, 1)
    assert set(changes) == {
        *(f"item:{one}" for one in (service.first, service.third, service.contract)),
        f"doc:{CONCEPT}",
    }
    assert "Thank you alpha" in await account.text(f"item:{service.contract}")
    service.delete()
    changes, _ = await account.delta(last.next_cursor)
    gone = {item_id for item_id, change in changes.items() if change.is_deleted}
    assert gone == {f"item:{service.second}", f"file:{service.file}"}


async def test_moved_items() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    service.move()
    changes, _ = await account.delta(cursor)
    moved = changes[f"item:{service.second}"].item
    assert moved is not None and moved.access is not None
    assert "12" in {reader_.provider_id for reader_ in moved.access.readers}
    assert changes[f"item:{service.third}"].is_deleted


async def test_other_readers_or_names_write_the_board_again() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    service.access_lost()
    changes, last = await account.delta(cursor)
    record = changes[f"item:{service.contract}"].item
    assert record is not None and record.access is not None
    assert "12" not in {reader_.provider_id for reader_ in record.access.readers}
    assert (await account.delta(last.next_cursor))[0] == {}


async def test_a_removed_file_is_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    service.items[service.second]["assets"] = []
    service._touch(service.second)
    changes, _ = await account.delta(cursor)
    assert changes[f"file:{service.file}"].is_deleted
    # The same while the whole board is written again.
    service.boards[ROADMAP]["name"] = "New name"
    changes, _ = await account.delta(cursor)
    assert changes[f"file:{service.file}"].is_deleted
    monkeypatch.setattr(full_pass, "MAX_ITEMS_WITH_FILES", 0)
    account = Account()
    assert (await account.full())[1]["files"] == {}


async def test_many_missing_docs_ask_for_a_full_pass() -> None:
    account = Account()
    service = account.service
    names = [str(number) for number in range(2100, 2130)]
    for name in names:
        service._doc(name, f"Doc {name}", "text")
    files = [{"__typename": "FileDocValue", "object_id": name} for name in names]
    value = service._value("files", "Files", "file", "", __typename="FileValue")
    service.items[service.first]["column_values"].append(value | {"files": files})
    found, cursor = await account.full()
    assert f"doc:{names[-1]}" in found
    service.texts = {}
    changes, last = await account.delta(cursor, page_size=10)
    assert changes == {} and last.full_pass_needed


async def test_docs_that_are_gone() -> None:
    account = Account()
    _, cursor = await account.full()
    del account.service.texts[CONCEPT]
    changes, last = await account.delta(cursor)
    assert changes[f"doc:{CONCEPT}"].is_deleted
    assert last.next_cursor["doc_sigs"] == {} and "missing_docs" not in last.next_cursor
    # Its item still names it, and is read again.
    account.service._touch(account.service.first)
    changes, _ = await account.delta(last.next_cursor)
    assert set(changes) == {f"item:{account.service.first}"}, "deleted twice"


@pytest.mark.parametrize("cursor", [{}, {"phase": "full"}, {"phase": "done"}])
async def test_a_delta_without_a_start_needs_a_full_pass(cursor: dict[str, Any]) -> None:
    account = Account()
    page = await account.change_page(cursor)
    assert page.full_pass_needed and not page.has_more and account.calls == []


async def test_a_long_break_needs_a_full_pass() -> None:
    account = Account()
    _, cursor = await account.full()
    cursor["started_at"] = (now() - timedelta(days=7)).isoformat()
    assert (await account.change_page(cursor)).full_pass_needed


async def test_other_boards_need_a_full_pass() -> None:
    account = Account()
    _, cursor = await account.full()
    account.service.boards[DEALS]["state"] = "archived"
    assert (await account.change_page(cursor)).full_pass_needed
    account.credential["board_ids"] = [ROADMAP, HANDBOOK, SECRET]
    assert (await account.change_page(cursor)).full_pass_needed


async def _gap(account: Account, cursor: dict[str, Any]) -> None:
    changes, last = await account.delta(cursor)
    assert changes == {} and last.full_pass_needed
    assert last.next_cursor == cursor, "a later delta starts from the same place"


@pytest.mark.parametrize(
    ("event", "data"),
    [
        ("delete_group", {"group_id": "topics"}),
        ("archive_group", {}),
        ("batch_delete_pulses", {"count": 3}),
        ("delete_pulse", None),
        ("delete_pulse", {"pulse_id": "odd"}),
    ],
)
async def test_removals_without_a_name_need_a_full_pass(event: str, data: Any) -> None:
    account = Account()
    _, cursor = await account.full()
    account.service.logs.append((account.service.tick(), ROADMAP, event, json.dumps(data)))
    await _gap(account, cursor)


async def test_scans_that_cannot_tell_need_a_full_pass() -> None:
    account = Account()
    _, cursor = await account.full()
    account.instead["Changes"] = [refusal(HEAVY)]
    await _gap(account, cursor)
    account.twist["Changes"] = lambda data: data["boards"][0].update(state="deleted")
    await _gap(account, cursor)
    account.twist.clear()
    account.service.tick()
    for _ in range(1000):
        account.service.log(ROADMAP, "update_column_value", account.service.first)
    await _gap(account, cursor)


async def test_several_removed_items_in_one_event() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    ids = [int(service.second), int(service.third), "odd"]
    for one in ids[:2]:
        service.items[str(one)]["state"] = "deleted"
    data = json.dumps({"pulse_ids": ids})
    service.logs.append((service.tick(), ROADMAP, "batch_delete_pulses", data))
    service.logs.append((service.now, ROADMAP, "odd", "no json"))
    changes, _ = await account.delta(cursor)
    assert {f"item:{one}" for one in ids[:2]} <= set(changes)


async def _listed_again(account: Account, cursor: dict[str, Any]) -> None:
    count = len(account.calls)
    changes, last = await account.delta(cursor)
    assert not last.full_pass_needed
    assert "BoardItems" in account.names()[count:]
    assert f"item:{account.service.first}" in changes


async def test_too_many_changes_list_the_board_again() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    restored = json.dumps({"group_id": "topics"})
    service.logs.append((service.tick(), ROADMAP, "restore_group", restored))
    await _listed_again(account, cursor)
    service.logs.clear()
    for _ in range(100):
        service.comment(service.first, "again", service.tick())
    await _listed_again(account, cursor)
    account = Account()
    _, cursor = await account.full()
    for one in range(100):
        account.service._item(ROADMAP, f"New {one}", "text", account.service.tick())
    await _listed_again(account, cursor)


async def _old_comments(account: Account, count: int) -> dict[str, Any]:
    """An old comment of the third item, below ``count`` younger ones that are old as well."""
    service = account.service
    update = service.comment(service.third, "the oldest", service.early())
    for _ in range(count):
        service.comment(service.first, "younger", service.early())
    return update


async def test_replies_to_old_comments() -> None:
    account = Account()
    service = account.service
    update = await _old_comments(account, 150)
    _, cursor = await account.full()
    service.reply(update, "late answer")
    changes, _ = await account.delta(cursor)
    assert set(changes) == {f"item:{service.third}"}
    assert [given["page"] for given in account.variables("OlderUpdates")] == [2]


async def test_replies_to_very_old_comments_list_the_board_again() -> None:
    account = Account()
    update = await _old_comments(account, 700)
    _, cursor = await account.full()
    account.service.reply(update, "late answer")
    await _listed_again(account, cursor)
    assert len(account.variables("OlderUpdates")) == 5


async def test_comments_of_the_board_itself_are_not_followed() -> None:
    account = Account(include_updates=False)
    service = account.service
    _, cursor = await account.full()
    service.comment(service.first, "not wanted", service.tick())
    assert (await account.delta(cursor))[0] == {}
    account = Account()
    _, cursor = await account.full()
    update = account.service.comment(service.first, "of nobody", account.service.tick())
    account.service.reply(update, "of nobody")
    update["item_id"] = None
    assert (await account.delta(cursor))[0] == {}


async def test_many_changed_items_in_smaller_parts() -> None:
    account = Account()
    service = account.service
    _, cursor = await account.full()
    for item_id in (service.first, service.second, service.third):
        service._touch(item_id)
    account.instead["Items"] = [refusal(HEAVY)]
    changes, _ = await account.delta(cursor, 2)
    assert len([one for one in changes if one.startswith("item:")]) == 3
    assert [len(given["ids"]) for given in account.variables("Items")][:2] == [2, 1]
    account.instead["Items"] = [refusal(HEAVY)]
    with pytest.raises(MondayTooHeavyError):
        await account.delta(cursor, 1)


async def test_times_are_sent_in_utc() -> None:
    account = Account()
    _, cursor = await account.full()
    await account.delta(cursor)
    asked = account.variables("Changes")[0]
    assert asked["since"] < asked["from"] < iso(now())
