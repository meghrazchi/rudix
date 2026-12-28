"""Pipedrive connector: files of gone records, one bad record, amounts, and a lone user."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.pipedrive.normalizer import money
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError, MissingItem
from tests.test_connector_pipedrive import IDS, Fake, ok


@pytest.fixture
def fake() -> Fake:
    return Fake()


async def gone(fake: Fake, *items: str) -> set[str]:
    return await fake.adapter.find_gone(
        items=[MissingItem(provider_item_id=item, item_type="record") for item in items],
        provider_source_id=None,
        decrypted_credential=fake.credential,
    )


@pytest.mark.parametrize(
    ("amount", "text"),
    [
        (1234567, "1234567 EUR"),
        (1234567.89, "1234567.89 EUR"),
        (100, "100 EUR"),
        (0, "0 EUR"),
        (0.1 + 0.2, "0.3 EUR"),
        (-250000.5, "-250000.5 EUR"),
    ],
)
def test_amounts_keep_every_digit(amount: float, text: str) -> None:
    assert money(amount, "EUR") == text


async def test_what_all_users_may_read_is_open_to_them_only(fake: Fake) -> None:
    """Never to members of the Rudix organization without a Pipedrive seat."""
    service = fake.service
    items, _ = await fake.full()
    assert not any(
        item.access and item.access.mode is ItemAccessMode.public_in_source
        for item in items.values()
    )
    access = items[service.first].access
    assert access is not None
    [group] = access.readers
    assert (group.kind.value, group.provider_id) == ("group", "users:3")

    people = [service._user(number) for number in (1, 2, 3)]
    people[1]["active_flag"] = False
    people[2]["activated"] = False
    # Joined after the listing: nothing says yet that this user may read the record.
    people.append({**people[0], "id": 4, "is_you": False})
    fake.on("/api/v1/users", ok(people))
    asked = [group.provider_id, "users:4", "other"]
    found = await fake.adapter.fetch_group_members(
        group_ids=asked, decrypted_credential=fake.credential
    )
    assert {entry.group_id: [m.provider_id for m in entry.members] for entry in found} == {
        "users:3": ["1", "3"],
        "users:4": ["1", "3", "4"],
        "other": [],
    }
    assert [member.email for member in found[0].members] == [service.person_of(1), None]


async def test_no_groups_and_unreadable_users(fake: Fake) -> None:
    none = await fake.adapter.fetch_group_members(
        group_ids=[], decrypted_credential=fake.credential
    )
    assert none == [] and fake.paths == []
    fake.on("/api/v1/users", httpx.Response(403))
    with pytest.raises(ConnectorPermissionError):
        await fake.adapter.fetch_group_members(
            group_ids=["users:3"], decrypted_credential=fake.credential
        )


async def test_files_go_with_their_deleted_deal(fake: Fake) -> None:
    service = fake.service
    _, cursor = await fake.full()
    service._row(service.first)[2].update(is_deleted=True, status="deleted")
    service._touch(service.first)
    changes, _, _ = await fake.delta(cursor)
    removed = {change.provider_item_id for change in changes if change.is_deleted}
    assert {service.first, service.paper} <= removed
    items, _ = await fake.full()
    assert service.paper not in items
    assert await gone(fake, service.paper) == {service.paper}
    found = await fake.adapter.download_file_content(
        provider_item_id=service.paper, mime_type=None, decrypted_credential=fake.credential
    )
    assert found is None


async def test_a_file_of_a_deal_that_cannot_be_opened_is_closed(fake: Fake) -> None:
    service = fake.service
    deal = service.first.partition(":")[2]
    fake.on(f"/api/v2/deals/{deal}", httpx.Response(403))
    fake.on(f"/api/v1/deals/{deal}/permittedUsers", httpx.Response(403))
    more = [service._file(service.first, f"{name}.pdf", b"%PDF") for name in ("b", "c")]
    items, _ = await fake.full()
    for item in (service.paper, *more):
        access = items[item].access
        assert access is not None and access.mode is ItemAccessMode.unknown


@pytest.mark.parametrize("link", ["product_id", "project_id"])
async def test_a_file_on_something_with_unknown_readers_is_closed(fake: Fake, link: str) -> None:
    service = fake.service
    service.files[int(service.paper.partition(":")[2])][link] = 5
    items, _ = await fake.full()
    access = items[service.paper].access
    assert access is not None and access.mode is ItemAccessMode.unknown


@pytest.mark.parametrize("status", [400, 404])
async def test_one_unreadable_record_does_not_end_the_run(fake: Fake, status: int) -> None:
    service = fake.service
    before, cursor = await fake.full()
    deal = service.first.partition(":")[2]

    def broken(request: httpx.Request) -> httpx.Response | None:
        asked = request.url.params.get("deal_id")
        return httpx.Response(status) if asked == deal else None

    fake.override = broken
    items, _ = await fake.full()
    assert set(before) - set(items) == {service.first}
    # Still there, so the engine keeps it.
    assert await gone(fake, service.first) == set()
    service._touch(service.first)
    service._note(service.first, "one more")
    changes, _, _ = await fake.delta(cursor)
    found = {change.provider_item_id for change in changes}
    assert service.first not in found and service.paper in found


async def test_unreadable_permissions_and_checks(fake: Fake) -> None:
    service = fake.service
    deal = service.first.partition(":")[2]
    fake.on(f"/api/v1/deals/{deal}/permittedUsers", httpx.Response(400))
    items, _ = await fake.full()
    access = items[service.first].access
    assert access is not None and access.mode is ItemAccessMode.unknown
    fake.on(f"/api/v2/deals/{deal}", httpx.Response(400))
    assert await gone(fake, service.first) == set()


async def test_people_who_change_during_the_changes_ask_for_a_full_pass(fake: Fake) -> None:
    _, cursor = await fake.full()
    page = await fake.adapter.delta_sync(
        decrypted_credential=fake.credential, cursor=cursor, page_size=2, **IDS
    )
    assert page.has_more and page.next_cursor is not None
    fake.on("/api/v1/users", ok([fake.service._user(number) for number in (1, 2)]))
    _, _, again = await fake.delta(page.next_cursor)
    assert again


async def test_many_mail_attachments_do_not_look_like_an_endless_list(fake: Fake) -> None:
    fake.credential["objects"] = ["deals"]
    calls: list[int] = []

    def mail(request: httpx.Request) -> httpx.Response | None:
        if request.url.path != "/api/v1/files":
            return None
        start = int(request.url.params["start"])
        calls.append(start)
        row: dict[str, Any] = {"id": start + 1, "mail_message_id": "m"}
        return ok([row], pagination={"more_items_in_collection": start < 24})

    fake.override = mail
    cursor: dict[str, Any] = {}
    quiet = 0
    while True:
        page = await fake.adapter.list_items(
            decrypted_credential=fake.credential, cursor=cursor, page_size=2, **IDS
        )
        quiet += cursor.get("stage") == 5
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert calls == list(range(25))
    assert quiet == 3


async def test_other_files_of_a_deleted_deal_stay(fake: Fake) -> None:
    """A file that also hangs on the deal but belongs elsewhere is not removed with it."""
    service = fake.service
    _, cursor = await fake.full()
    deal = service.first.partition(":")[2]
    service._row(service.first)[2].update(is_deleted=True, status="deleted")
    service._touch(service.first)
    paper = service.files[int(service.paper.partition(":")[2])]
    rows = [{**paper, "id": 901, "deal_id": 4}, {**paper, "id": 902, "file_name": "clip.mp4"}]
    fake.on(f"/api/v1/deals/{deal}/files", ok(rows, pagination={}))
    changes, _, _ = await fake.delta(cursor)
    removed: set[str] = {entry.provider_item_id for entry in changes if entry.is_deleted}
    assert "file:901" not in removed and "file:902" not in removed
