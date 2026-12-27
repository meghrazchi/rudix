"""Zoho CRM connector: passes, changes, and texts, without any account."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.zoho_crm import passes, reader
from app.domains.connectors.providers.zoho_crm.adapter import ZohoCrmConnectorAdapter
from app.domains.connectors.providers.zoho_crm.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.zoho_crm.registration import REGISTRATION
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    DeltaItem,
    Download,
    MissingItem,
)
from tests.connector_simulation.providers.zoho_crm import ZohoCrm
from tests.connector_simulation.wire import Call

ORG, CONNECTION, SOURCE = str(uuid4()), str(uuid4()), str(uuid4())
TOKEN = "placeholder-token"
IDS: dict[str, Any] = {
    "organization_id": ORG,
    "connection_id": CONNECTION,
    "external_source_id": SOURCE,
    "provider_source_id": None,
}
Override = Callable[[httpx.Request], httpx.Response | None]


class Fake:
    """The simulated organization behind a mock transport, with room to change answers."""

    def __init__(self) -> None:
        self.service = ZohoCrm("alpha")
        self.service.auth.access = TOKEN
        self.override: Override = lambda request: None
        self.requests: list[httpx.Request] = []
        self.adapter = ZohoCrmConnectorAdapter(transport=httpx.MockTransport(self._handle))
        self.credential: dict[str, Any] = {
            "access_token": TOKEN,
            "api_domain": "https://www.zohoapis.eu",
            "zoho_domain": "zoho.eu",
            "connection_scope": "one",
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        self.requests.append(request)
        return self.override(request) or self.service.answer(Call.of(request))

    @property
    def paths(self) -> list[str]:
        return [request.url.path.removeprefix("/crm/v8") for request in self.requests]

    def on(self, path: str, answer: httpx.Response | Override) -> None:
        previous = self.override

        def override(request: httpx.Request) -> httpx.Response | None:
            if request.url.path == f"/crm/v8{path}":
                found = answer if isinstance(answer, httpx.Response) else answer(request)
                if found is not None:
                    return found
            return previous(request)

        self.override = override

    def forget(self) -> None:
        for memory in (self.adapter._facts, self.adapter._texts, self.adapter._indexes):
            memory._entries.clear()

    async def full(self, page_size: int = 2) -> tuple[dict[str, NormalizedExternalItem], dict]:
        items: dict[str, NormalizedExternalItem] = {}
        cursor: dict = {}
        for _ in range(60):
            page = await self.adapter.list_items(
                decrypted_credential=self.credential, cursor=cursor, page_size=page_size, **IDS
            )
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                return items, cursor
            cursor = page.next_cursor or {}
        raise AssertionError("the full pass does not end")

    async def delta(
        self, cursor: dict, page_size: int = 2
    ) -> tuple[dict[str, DeltaItem], dict, bool]:
        changes: dict[str, DeltaItem] = {}
        for _ in range(80):
            page = await self.adapter.delta_sync(
                decrypted_credential=self.credential, cursor=cursor, page_size=page_size, **IDS
            )
            changes.update({item.provider_item_id: item for item in page.items})
            cursor = page.next_cursor or {}
            if not page.has_more:
                return changes, cursor, page.full_pass_needed
        raise AssertionError("the changes do not end")

    async def download(self, item_id: str, digest: str = "") -> Any:
        return await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type="text/plain",
            decrypted_credential=self.credential,
            metadata={"text": digest},
        )

    async def gone(self, *ids: str) -> set[str]:
        return await self.adapter.find_gone(
            items=[MissingItem(provider_item_id=key, item_type="record") for key in ids],
            provider_source_id=None,
            decrypted_credential=self.credential,
        )


@pytest.fixture
def fake() -> Fake:
    return Fake()


def error(status: int, code: str) -> httpx.Response:
    return httpx.Response(status, json={"code": code, "status": "error"})


def key_of(item_id: str) -> str:
    return item_id.partition(":")[2]


def test_registration_reads_only() -> None:
    assert PROVIDER_KEY == REGISTRATION.key == "zoho_crm"
    assert isinstance(ADAPTER, ZohoCrmConnectorAdapter)
    assert REGISTRATION.oauth is not None
    assert all(scope.endswith(".READ") for scope in REGISTRATION.oauth.default_scopes)
    for bad in ("zoho.evil.test", "zoho.eu.evil.test", "evil.test/zoho.eu", "zohoxeu", "ZOHO.EU"):
        with pytest.raises(ValueError, match="zoho_domain"):
            REGISTRATION.oauth.resolve_endpoint(
                REGISTRATION.oauth.token_endpoint, {"zoho_domain": bad}
            )


async def test_contract(fake: Fake) -> None:
    await run_adapter_contract_suite(
        fake.adapter, organization_id=ORG, connection_id=CONNECTION, credential=fake.credential
    )


async def test_full_pass_and_a_repeat_give_the_same(fake: Fake) -> None:
    items, _ = await fake.full()
    assert set(items) == set(fake.service.expected)
    again, _ = await fake.full()
    assert {k: i.content_hash for k, i in items.items()} == {
        k: i.content_hash for k, i in again.items()
    }
    first = items[fake.service.first]
    assert first.source_url == (
        f"https://crm.zoho.eu/crm/org808232144/tab/Potentials/{key_of(fake.service.first)}"
    )
    content, name, mime = await fake.download(first.provider_item_id, first.content_hash)
    text = content.decode()
    assert "Amount: 1234567.89 EUR" in text and "called on Monday" in text
    assert "Hidden Contact" not in text
    assert (name, mime) == (f"deal-{key_of(fake.service.first)}.txt", "text/plain")


async def test_a_first_pass_costs_few_calls(fake: Fake) -> None:
    await fake.full(page_size=100)
    paths = fake.paths
    # Only the three records with notes are asked for them.
    assert sum(path.endswith("/Notes") and path != "/Notes" for path in paths) == 3
    assert paths.count("/settings/data_sharing") == paths.count("/org") == 1
    assert len(paths) <= 30


async def test_a_remembered_text_is_the_listed_one(fake: Fake) -> None:
    items, _ = await fake.full()
    before = len(fake.requests)
    first = items[fake.service.first]
    assert not isinstance(await fake.download(first.provider_item_id, first.content_hash), Download)
    assert len(fake.requests) == before
    # Another text than the listed one is never handed out.
    second = await fake.download(fake.service.second, "another")
    assert isinstance(second, Download)
    assert [r.provider_id for r in second.access.readers] == ["Deals:owner:1002"]


async def test_downloads_of_nothing(fake: Fake) -> None:
    assert await fake.download("task:1") is None
    assert await fake.download("deal:../users") is None
    assert await fake.download("deal:404") is None
    fake.service._row(fake.service.first)[2]["Record_Status__s"] = "Draft"
    assert await fake.download(fake.service.first) is None
    fake.credential["objects"] = ["leads"]
    with pytest.raises(ConnectorContentError):
        await fake.download(fake.service.first)


async def test_changes(fake: Fake) -> None:
    service = fake.service
    _, cursor = await fake.full()
    changes, cursor, again = await fake.delta(cursor)
    assert not changes and not again
    service.edit()
    service.delete()
    service.convert()
    service.new()
    draft = service._row(service.second)[2]
    draft["Record_Status__s"] = "Draft"
    service._touch(service.second)
    changes, cursor, again = await fake.delta(cursor)
    assert not again
    gone = {key for key, change in changes.items() if change.is_deleted}
    assert gone == {service.third, service.lead, service.second}
    assert service.first in changes and service.account in changes
    assert set(cursor) == {"phase", "org", "facts", "since"}


async def test_a_right_that_changes_asks_for_a_full_pass(fake: Fake) -> None:
    _, cursor = await fake.full()
    fake.service.sharing["Leads"] = "public"
    fake.forget()
    _, cursor, again = await fake.delta(cursor)
    assert again
    _, _, again = await fake.delta(cursor)
    assert not again


async def test_another_organization_starts_over(fake: Fake) -> None:
    _, cursor = await fake.full()
    other = {**cursor, "org": "1"}
    page = await fake.adapter.delta_sync(
        decrypted_credential=fake.credential, cursor=other, page_size=2, **IDS
    )
    assert page.full_pass_needed and not page.items
    listed = await fake.adapter.list_items(
        decrypted_credential=fake.credential, cursor=other, page_size=2, **IDS
    )
    assert listed.next_cursor and listed.next_cursor["org"] == "808232144"
    assert not listed.items and listed.next_cursor["stage"] == 0


async def test_many_removals_are_checked_by_a_full_pass(
    fake: Fake, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(passes, "MAX_DELTA_REMOVALS", 1)
    _, cursor = await fake.full()
    fake.service.delete()
    fake.service._remove(fake.service.lead)
    changes, _, again = await fake.delta(cursor)
    assert again
    assert sum(change.is_deleted for change in changes.values()) <= 1


async def test_a_long_list_of_deletions(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    _, cursor = await fake.full()
    rows = [
        {"id": "11", "deleted_time": None},
        {"id": "12", "deleted_time": "2001-01-01T00:00:00+00:00"},
        {"id": None},
    ]
    body = {"data": rows, "info": {"more_records": True}}
    fake.on("/Deals/deleted", httpx.Response(200, json=body))
    monkeypatch.setattr(passes, "MAX_DELETED_PAGES", 2)
    changes, _, again = await fake.delta(cursor)
    assert set(changes) == {"deal:11"} and again
    assert fake.paths.count("/Deals/deleted") == 2


async def test_find_gone(fake: Fake) -> None:
    service = fake.service
    service.delete()
    service.convert()
    service._row(service.second)[2]["Record_Status__s"] = "Trash"
    asked = (service.first, service.second, service.third, service.lead, service.account)
    assert await fake.gone(*asked, "file:1", "deal:x") == {
        service.second,
        service.third,
        service.lead,
        "file:1",
        "deal:x",
    }
    fake.credential["objects"] = ["leads"]
    assert await fake.gone(service.first) == {service.first}


async def test_an_unclear_answer_keeps_records(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    service = fake.service
    service.delete()
    bad = key_of(service.first)

    def refuse(request: httpx.Request) -> httpx.Response | None:
        ids = request.url.params.get("ids", "")
        return error(400, "INVALID_DATA") if bad in ids else None

    fake.on("/Deals", refuse)
    assert await fake.gone(service.first, service.second, service.third) == {service.third}
    fake.on("/Deals", error(403, "NO_PERMISSION"))
    assert await fake.gone(service.third) == set()
    monkeypatch.setattr(reader, "PAGE_SECONDS", -1)
    assert await fake.gone(service.third) == set()


async def test_a_module_that_cannot_be_read_keeps_its_records(fake: Fake) -> None:
    fake.on(
        "/settings/fields",
        lambda request: (
            error(400, "INVALID_MODULE") if request.url.params["module"] == "Deals" else None
        ),
    )
    items, _ = await fake.full()
    assert items and not any(key.startswith("deal:") for key in items)
    assert await fake.gone(fake.service.first) == set()


async def test_a_refused_list_does_not_stop_the_others(fake: Fake) -> None:
    _, cursor = await fake.full()
    fake.on("/Deals", error(403, "NO_PERMISSION"))
    items, _ = await fake.full()
    assert {key.partition(":")[0] for key in items} == {"account", "lead", "solution"}
    _, _, again = await fake.delta(cursor)
    assert again
    for name in ("Accounts", "Leads", "Solutions"):
        fake.on(f"/{name}", error(400, "INVALID_MODULE"))
    with pytest.raises(ConnectorContentError):
        await fake.full()


async def test_two_modules_with_other_settings(fake: Fake) -> None:
    fake.credential.update(objects=["solutions", "leads"], include_notes=False)
    items, cursor = await fake.full()
    assert {key.partition(":")[0] for key in items} == {"lead", "solution"}
    fake.service.convert()
    changes, _, _ = await fake.delta(cursor)
    assert changes[fake.service.lead].is_deleted
    assert not any(path.endswith("Notes") for path in fake.paths)


# -- lists that behave strangely -----------------------------------------------------------------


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
    assert "without a parent" in text and "of another record" not in text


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


async def test_group_members_ask_only_when_needed(fake: Fake) -> None:
    assert (
        await fake.adapter.fetch_group_members(group_ids=[], decrypted_credential=fake.credential)
        == []
    )
    assert not fake.requests
    groups = await fake.adapter.fetch_group_members(
        group_ids=["Accounts:all", "Deals:owner:1002"], decrypted_credential=fake.credential
    )
    assert [len(group.members) for group in groups] == [5, 3]
    assert groups[1].members[0].email == fake.service.person("vera")


async def test_no_chosen_module_is_readable(fake: Fake) -> None:
    fake.on("/settings/fields", error(403, "NO_PERMISSION"))
    with pytest.raises(ConnectorPermissionError):
        await fake.full()


async def test_records_that_cannot_be_used(fake: Fake) -> None:
    _, cursor = await fake.full()
    fake.service.add_odd()
    changes, _, _ = await fake.delta(cursor)
    items, _ = await fake.full()
    assert set(items) == set(fake.service.expected)
    kept = {key for key, change in changes.items() if not change.is_deleted}
    assert kept <= set(items) and len(kept) == 1


async def test_a_draft_without_an_id_and_a_row_nobody_asked_for(fake: Fake) -> None:
    _, cursor = await fake.full()
    rows = [{"id": None, "Record_Status__s": "Draft", "Modified_Time": "2030-01-01T00:00:00Z"}]
    body = {"data": rows, "info": {"more_records": False}}
    fake.on("/Deals", httpx.Response(200, json=body))
    changes, _, _ = await fake.delta(cursor)
    assert not changes
    body["data"] = [{"id": "999"}]
    fake.on("/Deals", httpx.Response(200, json=body))
    assert await fake.gone(fake.service.first) == {fake.service.first}


async def test_a_module_that_disappears_during_a_run(fake: Fake) -> None:
    _, cursor = await fake.full()
    last = {**cursor, "stage": 4, "at": None}
    page = await fake.adapter.list_items(
        decrypted_credential=fake.credential, cursor=last, page_size=2, **IDS
    )
    assert not page.items and not page.has_more
    started = {**cursor, "phase": "delta", "since": cursor["started"], "removed": 0, "again": False}
    changes = await fake.adapter.delta_sync(
        decrypted_credential=fake.credential,
        cursor={**started, "stage": 99},
        page_size=2,
        **IDS,
    )
    assert not changes.items and not changes.has_more and changes.next_cursor
