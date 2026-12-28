"""Zoho CRM connector: lists that behave strangely, and notes."""

from __future__ import annotations

import httpx
import pytest

from app.domains.connectors.providers.zoho_crm import passes, reader
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from tests.test_connector_zoho_crm import Fake, error, fake, key_of

__all__ = ["fake"]


async def test_a_page_that_takes_long_goes_on_later(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every page ends after one record; nothing is lost and nothing loops."""
    _, cursor = await fake.full()
    fake.service.edit()
    fake.service.new()
    monkeypatch.setattr(passes, "MAX_WAITS", 0)
    monkeypatch.setattr(reader, "PAGE_SECONDS", -1)
    items, _ = await fake.full(page_size=100)
    assert set(items) == set(fake.service.expected)
    changes, _, _ = await fake.delta(cursor, page_size=100)
    assert {fake.service.first, fake.service.account} <= set(changes)


async def test_the_note_index_is_read_in_portions(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "INDEX_CALLS", 1)
    rows = fake.service.notes
    numbers = list(rows)

    def one_by_one(request: httpx.Request) -> httpx.Response | None:
        if request.url.params.get("per_page") == "1":
            return None
        at = int(request.url.params.get("page_token") or 0)
        more = at + 1 < len(numbers)
        info = {"more_records": more, "next_page_token": str(at + 1) if more else None}
        return httpx.Response(200, json={"data": [rows[numbers[at]]], "info": info})

    fake.on("/Notes", one_by_one)
    items, _ = await fake.full(page_size=100)
    assert fake.paths.count("/Notes") == 1 + len(numbers)
    assert set(items) == set(fake.service.expected)
    asked = [path for path in fake.paths if path.endswith("/Notes") and path != "/Notes"]
    assert len(asked) == 3


@pytest.mark.parametrize("why", ["refused", "too many"])
async def test_without_a_whole_index_every_record_is_asked(
    fake: Fake, monkeypatch: pytest.MonkeyPatch, why: str
) -> None:
    expected, _ = await fake.full(page_size=100)
    fake.requests.clear()
    token = iter(range(1, 100))

    def notes(request: httpx.Request) -> httpx.Response | None:
        if request.url.params.get("per_page") == "1":
            return None
        if why == "refused":
            return error(400, "PAGINATION_LIMIT_EXCEEDED")
        info = {"more_records": True, "next_page_token": str(next(token))}
        return httpx.Response(200, json={"data": [], "info": info})

    monkeypatch.setattr(reader, "MAX_INDEX_CALLS", 2)
    fake.on("/Notes", notes)
    items, _ = await fake.full(page_size=100)
    assert {k: i.content_hash for k, i in items.items()} == {
        k: i.content_hash for k, i in expected.items()
    }
    asked = [path for path in fake.paths if path.endswith("/Notes") and path != "/Notes"]
    assert len(asked) == len(items)


async def test_delta_uses_the_index_when_much_changed(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, cursor = await fake.full()
    for number in range(4):
        fake.service._deal(f"Bulk {number}", "1003")
    monkeypatch.setattr(reader, "INDEX_CALLS", 0)
    monkeypatch.setattr(passes, "MAX_WAITS", 2)
    changes, _, _ = await fake.delta(cursor)
    assert len(changes) == 4


async def test_records_of_one_second_need_a_token(fake: Fake) -> None:
    service = fake.service
    for number in range(5):
        service._deal(f"Import {number}", "1003")
    for item in list(service.expected):
        service._row(item)[2]["Modified_Time"] = "2026-01-01T10:00:00+02:00"
    items, _ = await fake.full()
    assert set(items) == set(service.expected)


async def test_a_token_that_ended_starts_the_list_again(fake: Fake) -> None:
    for item in list(fake.service.expected):
        fake.service._row(item)[2]["Modified_Time"] = "2026-01-01T10:00:00+02:00"
    failed: list[str] = []

    def expired(request: httpx.Request) -> httpx.Response | None:
        if "page_token" in request.url.params and not failed:
            failed.append("once")
            return error(400, "EXPIRED_VALUE")
        return None

    fake.on("/Deals", expired)
    items, _ = await fake.full()
    assert failed and set(items) == set(fake.service.expected)


async def test_a_service_that_ignores_the_time(fake: Fake) -> None:
    """The list is then read by token, and old rows are passed over."""
    expected, cursor = await fake.full()
    fake.service.edit()
    real = fake.service._since
    fake.service._since = lambda call: None if call.path.endswith("Deals") else real(call)  # type: ignore[method-assign]
    changes, _, _ = await fake.delta(cursor)
    assert fake.service.first in changes and fake.service.second not in changes
    items, _ = await fake.full()
    assert set(items) == set(expected)


async def test_a_list_that_does_not_move_on(fake: Fake) -> None:
    for info in ({"more_records": True}, {"more_records": True, "next_page_token": 7}):
        fake.on("/Deals", httpx.Response(200, json={"data": [], "info": info}))
        with pytest.raises(ConnectorProviderUnavailableError):
            await fake.full()


async def test_too_large_pages_are_asked_in_smaller_ones(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.zoho_crm.client.MAX_RESPONSE_BYTES", 9000)
    big = b"x" * 9001

    def answer(request: httpx.Request) -> httpx.Response | None:
        size = int(request.url.params.get("per_page", 0))
        return httpx.Response(200, content=big) if size > 1 else None

    fake.on("/Deals", answer)
    items, _ = await fake.full(page_size=8)
    assert set(items) == set(fake.service.expected)
    fake.on("/Deals", httpx.Response(200, content=big))
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full(page_size=8)


async def test_notes_of_a_record_on_several_pages(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "MAX_NOTE_PAGES", 2)
    note = next(iter(fake.service.notes.values()))
    path = f"/Deals/{key_of(fake.service.first)}/Notes"

    def notes(request: httpx.Request) -> httpx.Response:
        page = request.url.params["page"]
        own = {**note, "id": page, "Note_Content": f"part {page}"}
        other = {**note, "Parent_Id": {"id": "999"}, "Note_Content": "of another record"}
        unnamed = {"id": "5", "Note_Content": "without a parent"}
        body = {"data": [own, other, unnamed], "info": {"more_records": True}}
        return httpx.Response(200, json=body)

    fake.on(path, notes)
    text = (await fake.download(fake.service.first))[0].decode()
    assert "part 1" in text and "part 2" in text and "part 3" not in text
    # A note that names no parent may be of a record with fewer readers.
    assert "without a parent" not in text and "of another record" not in text


async def test_notes_are_left_out_where_zoho_has_none(fake: Fake) -> None:
    fake.on("/Notes", error(400, "INVALID_MODULE"))
    text = (await fake.download(fake.service.first))[0].decode()
    assert "called on Monday" not in text


async def test_many_changed_notes(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    _, cursor = await fake.full()
    monkeypatch.setattr(passes, "MAX_ROWS", 1)
    service = fake.service
    service._note(service.first, "one")
    service._note(service.account, "two")
    number = next(reversed(service.notes))
    del service.notes[number]["Parent_Id"]["module"]
    service._note(service.lead, "three")
    service.notes[next(reversed(service.notes))]["Parent_Id"] = None
    changes, _, _ = await fake.delta(cursor)
    assert set(changes) == {service.first, service.account}
