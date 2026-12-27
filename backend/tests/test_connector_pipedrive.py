"""Pipedrive connector: passes, changes, access, and files, without any account."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.pipedrive.adapter import PipedriveConnectorAdapter
from app.domains.connectors.providers.pipedrive.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.pipedrive.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
    DeltaItem,
    Download,
    MissingItem,
)
from tests.connector_simulation.providers.pipedrive import Pipedrive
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
    """The simulated company behind a mock transport, with room to change one answer."""

    def __init__(self) -> None:
        self.service = Pipedrive("alpha")
        self.service.auth.access = TOKEN
        self.override: Override = lambda request: None
        self.paths: list[str] = []
        self.adapter = PipedriveConnectorAdapter(transport=httpx.MockTransport(self._handle))
        self.credential: dict[str, Any] = {
            "access_token": TOKEN,
            "api_domain": self.service.site,
        }

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        self.paths.append(request.url.path)
        return self.override(request) or self.service.answer(Call.of(request))

    def on(self, path: str, response: httpx.Response) -> None:
        previous = self.override
        self.override = lambda request: response if request.url.path == path else previous(request)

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

    async def delta(self, cursor: dict) -> tuple[list[DeltaItem], dict, bool]:
        changes: list[DeltaItem] = []
        for _ in range(80):
            page = await self.adapter.delta_sync(
                decrypted_credential=self.credential, cursor=cursor, page_size=2, **IDS
            )
            changes += page.items
            cursor = page.next_cursor or {}
            if not page.has_more:
                return changes, cursor, page.full_pass_needed
        raise AssertionError("the changes do not end")

    async def text(self, item: NormalizedExternalItem) -> str:
        found = await self.adapter.download_file_content(
            provider_item_id=item.provider_item_id,
            mime_type=item.mime_type,
            decrypted_credential=self.credential,
        )
        assert isinstance(found, Download)
        return found[0].decode()


@pytest.fixture
def fake() -> Fake:
    return Fake()


def readers(item: NormalizedExternalItem) -> set[str]:
    assert item.access is not None
    return {reader.provider_id for reader in item.access.readers}


def ok(data: Any, **extra: Any) -> httpx.Response:
    return httpx.Response(200, json={"success": True, "data": data, "additional_data": extra})


def test_registration_reads_only() -> None:
    assert PROVIDER_KEY == REGISTRATION.key == "pipedrive"
    assert isinstance(ADAPTER, PipedriveConnectorAdapter)
    assert REGISTRATION.oauth is not None
    assert not any(scope.endswith(":full") for scope in REGISTRATION.oauth.default_scopes)
    assert "mail:read" not in REGISTRATION.oauth.default_scopes


async def test_contract(fake: Fake) -> None:
    await run_adapter_contract_suite(
        fake.adapter, organization_id=ORG, connection_id=CONNECTION, credential=fake.credential
    )


async def test_full_pass_and_a_repeat_give_the_same(fake: Fake) -> None:
    service = fake.service
    items, _ = await fake.full()
    assert set(items) == set(service.expected)
    again, _ = await fake.full()
    assert {key: item.content_hash for key, item in items.items()} == {
        key: item.content_hash for key, item in again.items()
    }
    first = items[service.first]
    assert readers(first) == {"users:3"}
    second = items[service.second]
    assert readers(second) == {"1", "2"}
    assert second.access is not None
    assert second.access.readers[0].email == service.person_of(1)
    text = await fake.text(first)
    assert "called on Monday" in text and "Pat Buyer" in text and "Stage: Qualified" in text
    assert first.source_url == f"{service.site}/deal/{service.first.partition(':')[2]}"
    paper = items[service.paper]
    assert paper.provider_parent_id == service.first
    assert paper.mime_type == "application/pdf"
    assert await fake.text(paper) == "%PDF offer"


async def test_settings_choose_what_is_read(fake: Fake) -> None:
    fake.credential.update(objects=["leads"], include_notes=False, include_files=False)
    items, _ = await fake.full()
    assert {key.partition(":")[0] for key in items} == {"lead"}
    assert "/api/v1/notes" not in fake.paths and "/api/v1/files" not in fake.paths


async def test_files_need_a_chosen_parent(fake: Fake) -> None:
    fake.credential["objects"] = ["organizations"]
    items, _ = await fake.full()
    assert {key.partition(":")[0] for key in items} == {"organization"}


async def test_a_name_is_left_out_when_a_reader_may_not_see_it(fake: Fake) -> None:
    service = fake.service
    for key in list(service.permitted):
        if key[0] == "persons":
            service.permitted[key] = {1}
    items, _ = await fake.full()
    assert "Pat Buyer" not in await fake.text(items[service.first])
    assert "Anvil Works" in await fake.text(items[service.first])


async def test_unreadable_names_and_missing_lists_are_left_out(fake: Fake) -> None:
    service = fake.service
    person = f"/api/v2/persons/{service.person}"
    fake.on(person, httpx.Response(403))
    fake.on("/api/v2/pipelines", ok(None))
    items, _ = await fake.full()
    text = await fake.text(items[service.first])
    assert "Pat Buyer" not in text and "Pipeline" not in text


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(403), httpx.Response(404), ok(None), ok(["1"]), ok([True])],
    ids=["forbidden", "missing", "no data", "strings", "booleans"],
)
async def test_permissions_that_cannot_be_read_close_the_item(
    fake: Fake, answer: httpx.Response
) -> None:
    key = fake.service.first.partition(":")[2]
    fake.on(f"/api/v1/deals/{key}/permittedUsers", answer)
    items, _ = await fake.full()
    for item_id in (fake.service.first, fake.service.paper):
        access = items[item_id].access
        assert access is not None and access.mode is ItemAccessMode.unknown
    assert "Pat Buyer" not in await fake.text(items[fake.service.first])


async def test_without_a_company_admin_no_group_is_named(fake: Fake) -> None:
    users = [{**fake.service._user(number), "is_you": False} for number in (1, 2, 3)]
    fake.on("/api/v1/users", ok(users))
    fake.on("/api/v1/users/me", ok({"id": 2, "active_flag": True, "access": []}))
    items, _ = await fake.full()
    assert all(item.access and item.access.mode.value == "restricted" for item in items.values())
    assert not any(
        reader.startswith("users") for item in items.values() for reader in readers(item)
    )


async def test_notes_of_other_records_stay_out_of_an_organization(fake: Fake) -> None:
    service = fake.service
    number = int(service.org.partition(":")[2])
    note = next(n for n in service.notes.values() if n["org_id"] == number and not n["deal_id"])
    service.notes[999] = {**note, "id": 999, "content": "for one contact", "person_id": 5}
    service.notes[998] = {**note, "id": 998, "content": "removed", "active_flag": False}
    items, _ = await fake.full()
    text = await fake.text(items[service.org])
    assert "moved to Berlin" in text
    assert "for one contact" not in text and "removed" not in text
    assert "called on Monday" not in text


async def test_converted_leads_and_deleted_deals_are_not_listed(fake: Fake) -> None:
    service = fake.service
    lead = service.lead.partition(":")[2]
    row = service.records["leads"][lead]
    fake.on("/api/v1/leads", ok([{**row, "deal_id": 4}]))
    items, _ = await fake.full()
    assert service.lead not in items
    found = await fake.adapter.download_file_content(
        provider_item_id=service.lead, mime_type=None, decrypted_credential=fake.credential
    )
    assert found is not None  # its own read still has no deal
    row["deal_id"] = 4
    assert (
        await fake.adapter.download_file_content(
            provider_item_id=service.lead, mime_type=None, decrypted_credential=fake.credential
        )
        is None
    )


async def test_changes_new_edit_delete(fake: Fake) -> None:
    service = fake.service
    before, cursor = await fake.full()
    changes, cursor, again = await fake.delta(cursor)
    assert not again
    assert cursor["phase"] == "delta"
    for change in changes:
        assert change.item is not None
        assert change.item.content_hash == before[change.provider_item_id].content_hash
    service.edit()
    service.delete()
    service.new()
    changes, _, again = await fake.delta(cursor)
    found = {change.provider_item_id: change for change in changes}
    assert not again
    assert found[service.third].is_deleted
    edited = found[service.first].item
    assert edited is not None and edited.content_hash != before[service.first].content_hash
    assert service.org in found and service.paper in found
    assert set(service.expected) - set(before) <= set(found)


async def test_changes_read_archived_leads_and_removed_files(fake: Fake) -> None:
    service = fake.service
    _, cursor = await fake.full()
    lead = service.lead.partition(":")[2]
    service.records["leads"][lead]["is_archived"] = True
    service._touch(service.lead)
    number = int(service.paper.partition(":")[2])
    service.files[number].update(active_flag=False, update_time="2999-01-01 00:00:00")
    changes, _, _ = await fake.delta(cursor)
    found = {change.provider_item_id: change for change in changes}
    assert found[service.paper].is_deleted
    assert found[service.lead].item is not None


async def test_changed_notes_of_records_that_are_not_read(fake: Fake) -> None:
    _, cursor = await fake.full()
    now = "2999-01-01T00:00:00Z"
    base = {"id": 1, "update_time": now, "deal_id": None, "org_id": None, "lead_id": None}
    notes = [{**base, "person_id": 3}, {**base, "deal_id": 424242}]
    fake.on("/api/v1/notes", ok(notes, pagination={}))
    fake.credential["objects"] = ["deals", "organizations", "leads"]
    changes, _, _ = await fake.delta(cursor)
    assert not any(change.is_deleted for change in changes)
    organizations_only = {**fake.credential, "objects": ["organizations"]}
    fake.credential = organizations_only
    _, cursor = await fake.full()
    fake.paths.clear()
    await fake.delta(cursor)
    assert "/api/v2/deals/424242" not in fake.paths


async def test_many_removals_are_left_to_a_full_pass(fake: Fake) -> None:
    service = fake.service
    _, cursor = await fake.full()
    for number in range(30):
        item = service._deal(f"short {number}", {1})
        service._row(item)[2].update(is_deleted=True, status="deleted")
    changes, _, again = await fake.delta(cursor)
    assert again
    assert sum(change.is_deleted for change in changes) <= 20


async def test_a_change_of_people_asks_for_a_full_pass(fake: Fake) -> None:
    _, cursor = await fake.full()
    users = [fake.service._user(number) for number in (1, 2)]
    fake.on("/api/v1/users", ok(users))
    _, after, again = await fake.delta(cursor)
    assert again
    _, _, again = await fake.delta(after)
    assert not again


@pytest.mark.parametrize("cursor", [{}, {"phase": "delta", "since": "2026-01-01T00:00:00Z"}])
async def test_an_unusable_cursor_asks_for_a_full_pass(fake: Fake, cursor: dict) -> None:
    _, _, again = await fake.delta(cursor)
    assert again


async def test_cursor_past_the_last_stage_ends(fake: Fake) -> None:
    _, cursor = await fake.full()
    page = await fake.adapter.list_items(
        decrypted_credential=fake.credential,
        cursor={**cursor, "stage": 99},
        page_size=2,
        **IDS,
    )
    assert not page.items and not page.has_more
    delta = await fake.adapter.delta_sync(
        decrypted_credential=fake.credential,
        cursor={
            **cursor,
            "phase": "delta",
            "since": cursor["started"],
            "stage": 99,
            "removed": 0,
            "again": False,
        },
        page_size=2,
        **IDS,
    )
    assert not delta.items and not delta.has_more


@pytest.mark.parametrize(
    ("path", "answer"),
    [
        ("/api/v2/deals", ok({"id": 1})),
        ("/api/v2/deals", ok([{"title": "no id"}])),
        ("/api/v1/leads", ok([], more_items_in_collection=True)),
        ("/api/v1/users", ok([{"name": "no id"}])),
        ("/api/v1/users", ok([{"id": 55}])),
    ],
)
async def test_broken_answers_end_the_run(fake: Fake, path: str, answer: httpx.Response) -> None:
    fake.on(path, answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_a_repeated_cursor_ends_the_run(fake: Fake) -> None:
    fake.on("/api/v2/deals", ok([], next_cursor="again"))
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_find_gone(fake: Fake) -> None:
    service = fake.service
    number = service.paper.partition(":")[2]
    there = [service.first, service.org, service.lead, service.paper]
    gone = ["deal:999999", "file:999999", "deal:../users", "person:1"]
    service.delete()
    gone.append(service.third)
    ask = [MissingItem(provider_item_id=item, item_type="record") for item in there + gone]
    found = await fake.adapter.find_gone(
        items=ask, provider_source_id=None, decrypted_credential=fake.credential
    )
    assert found == set(gone)
    fake.on(f"/api/v1/files/{number}", httpx.Response(403))
    fake.credential["objects"] = ["deals"]
    found = await fake.adapter.find_gone(
        items=ask[:4], provider_source_id=None, decrypted_credential=fake.credential
    )
    assert found == {service.org, service.lead, service.paper}


@pytest.mark.parametrize(
    "item_id", ["deal:abc", "person:1", "nothing", "deal:999999", "file:999999"]
)
async def test_download_of_nothing(fake: Fake, item_id: str) -> None:
    found = await fake.adapter.download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=fake.credential
    )
    assert found is None


async def test_answers_about_another_item_are_refused(fake: Fake) -> None:
    fake.on("/api/v1/files/5", ok({"id": 6}))
    with pytest.raises(ConnectorContentError):
        await fake.adapter.download_file_content(
            provider_item_id="file:5", mime_type=None, decrypted_credential=fake.credential
        )
    fake.on("/api/v2/deals/5", ok({"id": 6}))
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.adapter.download_file_content(
            provider_item_id="deal:5", mime_type=None, decrypted_credential=fake.credential
        )


async def test_long_note_lists_are_read_page_by_page_up_to_a_cap(fake: Fake) -> None:
    number = int(fake.service.first.partition(":")[2])
    asked: list[int] = []

    def endless(request: httpx.Request) -> httpx.Response | None:
        if request.url.path != "/api/v1/notes" or request.url.params.get("deal_id") != str(number):
            return None
        start = int(request.url.params["start"])
        asked.append(start)
        note = {"deal_id": number, "content": f"note at {start}", "user_id": 77}
        return ok([note], pagination={"more_items_in_collection": True, "next_start": start + 1})

    fake.override = endless
    items, _ = await fake.full()
    asked.clear()
    text = await fake.text(items[fake.service.first])
    assert asked == [0, 1, 2, 3, 4]
    assert "note at 4" in text and "Note (" in text


async def test_a_list_that_does_not_move_ends_the_run(fake: Fake) -> None:
    paging = {"more_items_in_collection": True, "next_start": 0}
    fake.on("/api/v1/leads", ok([], pagination=paging))
    with pytest.raises(ConnectorProviderUnavailableError):
        await fake.full()


async def test_stage_names_come_from_every_page(fake: Fake) -> None:
    def pages(request: httpx.Request) -> httpx.Response | None:
        if request.url.path != "/api/v2/stages":
            return None
        if "cursor" in request.url.params:
            return ok([{"id": 1, "name": "Qualified"}])
        return ok([{"id": 2, "name": "Other"}], next_cursor="more")

    fake.override = pages
    items, _ = await fake.full()
    assert "Stage: Qualified" in await fake.text(items[fake.service.first])


async def test_name_lists_stop_at_a_cap(fake: Fake) -> None:
    calls = 0

    def endless(request: httpx.Request) -> httpx.Response | None:
        nonlocal calls
        if request.url.path != "/api/v2/stages":
            return None
        calls += 1
        return ok([], next_cursor=f"c{calls}")

    items, _ = await fake.full()
    fake.override = endless
    await fake.text(items[fake.service.first])
    assert calls == 20


async def test_files_of_a_changed_record(fake: Fake) -> None:
    service = fake.service
    _, cursor = await fake.full()
    service._touch(service.first)
    deal = service.first.partition(":")[2]
    paper = service.files[int(service.paper.partition(":")[2])]
    rows = [
        {**paper, "id": 901, "active_flag": False},
        {**paper, "id": 902, "file_name": "clip.mp4"},
        {**paper, "id": 903, "person_id": service.person},
    ]
    pages: list[str] = []

    def files(request: httpx.Request) -> httpx.Response | None:
        if request.url.path != f"/api/v1/deals/{deal}/files":
            return None
        start = int(request.url.params["start"])
        pages.append(request.url.path)
        more = {"more_items_in_collection": True, "next_start": start + 1}
        return ok(rows if start == 0 else [], pagination=more)

    fake.override = files
    changes, _, _ = await fake.delta(cursor)
    found = {change.provider_item_id: change for change in changes}
    assert len(pages) == 5
    assert found["file:901"].is_deleted and "file:902" not in found
    assert found["file:903"].item is not None


async def test_changes_without_ids_are_ignored(fake: Fake) -> None:
    _, cursor = await fake.full()
    fake.on("/api/v2/deals/archived", ok([{"title": "no id"}]))
    changes, _, _ = await fake.delta(cursor)
    assert all(change.item or change.is_deleted for change in changes)


async def test_files_switched_off_are_gone(fake: Fake) -> None:
    fake.credential["include_files"] = False
    ask = [MissingItem(provider_item_id=fake.service.paper, item_type="attachment")]
    found = await fake.adapter.find_gone(
        items=ask, provider_source_id=None, decrypted_credential=fake.credential
    )
    assert found == {fake.service.paper}


async def test_a_record_without_optional_fields(fake: Fake) -> None:
    fake.service.add_sparse()
    items, _ = await fake.full()
    sparse = next(item for item in items.values() if item.title.startswith("Deal "))
    assert "Stage" not in await fake.text(sparse)


async def test_a_record_that_closes_during_the_changes_does_not_end_them(fake: Fake) -> None:
    service = fake.service
    _, cursor = await fake.full()
    service._touch(service.first)
    deal = service.first.partition(":")[2]
    fake.on(f"/api/v1/deals/{deal}/files", httpx.Response(404))
    note = {"id": 1, "deal_id": 555, "update_time": "2999-01-01T00:00:00Z"}
    fake.on("/api/v1/notes", ok([note]))
    fake.on("/api/v2/deals/555", httpx.Response(403))
    changes, _, _ = await fake.delta(cursor)
    assert service.first in {change.provider_item_id for change in changes}
    assert not any(change.is_deleted for change in changes)
