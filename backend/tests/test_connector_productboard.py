"""Productboard connector: listing, text, settings, errors, and safety. No network."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.productboard import normalizer, plugin
from app.domains.connectors.providers.productboard.adapter import ProductboardConnectorAdapter
from app.domains.connectors.providers.productboard.client import (
    MAX_ANSWER_BYTES,
    ProductboardRefusedError,
    page_cursor,
    productboard_client,
)
from app.domains.connectors.providers.productboard.config import parse_settings
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    MissingItem,
)
from app.workers.base_task import PermanentTaskError

ORG, CONNECTION = str(uuid4()), str(uuid4())
CREDENTIAL = {"access_token": "placeholder", "connection_scope": "one"}
NOTES = {**CREDENTIAL, "include_notes": True}


def uid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012d}"


CUSTOM = uid(900)


def entity(number: int, kind: str, name: str, parent: int | None = None, **fields: Any) -> dict:
    related = [{"type": "parent", "target": {"id": uid(parent)}}] if parent else []
    return {
        "id": uid(number),
        "type": kind,
        "fields": {"name": name, **fields},
        "relationships": {"data": related, "links": {"next": None}},
        "updatedAt": "2026-01-02T03:04:05Z",
        "links": {"html": f"https://acme.productboard.com/detail/{number}"},
    }


class Workspace:
    def __init__(self) -> None:
        self.entities: dict[str, dict] = {}
        self.notes: dict[str, dict] = {}
        self.types = ["product", "component", "feature"]
        self.requests: list[httpx.Request] = []
        self.override: Callable[[str, httpx.Request], httpx.Response | None] = lambda *_: None
        self.adapter = ProductboardConnectorAdapter(transport=httpx.MockTransport(self.handle))

    def add(self, row: dict) -> str:
        self.entities[row["id"]] = row
        return f"entity:{row['id']}"

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == "api.productboard.com" and request.method == "GET"
        path = request.url.path.removeprefix("/v2/")
        if (answer := self.override(path, request)) is not None:
            return answer
        if path == "entities/configurations":
            fields = {CUSTOM: {"name": "Effort"}, "name": {"name": "Name"}}
            return ok([{"type": kind, "fields": fields} for kind in self.types])
        if path == "entities":
            kind = request.url.params["type[]"]
            return ok([row for row in self.entities.values() if row["type"] == kind])
        if path == "notes":
            return ok(list(self.notes.values()))
        kind, _, item = path.partition("/")
        rows = self.entities if kind == "entities" else self.notes
        if item not in rows:
            return httpx.Response(404, json={"errors": []})
        return httpx.Response(200, json={"data": rows[item]})

    async def sync(
        self, credential: dict = CREDENTIAL, *, delta: bool = False, size: int = 50
    ) -> list[Any]:
        items: list[Any] = []
        cursor: dict = {}
        call = self.adapter.delta_sync if delta else self.adapter.list_items
        while True:
            page = await call(
                organization_id=ORG,
                connection_id=CONNECTION,
                external_source_id=None,
                provider_source_id=None,
                decrypted_credential=credential,
                cursor=cursor,
                page_size=size,
            )
            items += [entry.item for entry in page.items] if delta else page.items
            if not page.has_more:
                if delta:
                    assert page.full_pass_needed
                return items
            assert page.next_cursor is not None
            cursor = page.next_cursor

    async def text(self, item: Any, credential: dict = CREDENTIAL) -> str:
        found = await self.adapter.download_file_content(
            provider_item_id=item.provider_item_id,
            mime_type="text/plain",
            decrypted_credential=credential,
            metadata=item.metadata,
        )
        assert found is not None
        return found[0].decode()

    async def gone(self, *ids: str, credential: dict = CREDENTIAL) -> set[str]:
        return await self.adapter.find_gone(
            items=[MissingItem(item, "record") for item in ids],
            provider_source_id=None,
            decrypted_credential=credential,
        )


def ok(data: list, next_link: str | None = None) -> httpx.Response:
    return httpx.Response(200, json={"data": data, "links": {"next": next_link}})


@pytest.fixture
def space() -> Workspace:
    found = Workspace()
    found.add(entity(1, "product", "Shop"))
    found.add(entity(2, "component", "Checkout", parent=1))
    found.add(
        entity(
            3,
            "feature",
            "Cards",
            parent=2,
            description="<h1>Pay</h1><p>By &amp; with card<br/>today</p>",
            status={"id": "s", "name": "Planned"},
            health={"status": "atRisk"},
            workProgress={"value": 75, "mode": "manual"},
            timeframe={"startDate": "2026-01-01", "endDate": "2026-03-31"},
            teams=[{"id": "t", "name": "Payments"}, {"id": "u", "name": "Apps"}],
            tags=[{"name": "money"}],
            owner={"id": uid(5), "email": "olga@example.test"},
            **{CUSTOM: "12.50"},
        )
    )
    return found


async def test_contract(space: Workspace) -> None:
    await run_adapter_contract_suite(
        space.adapter, organization_id=ORG, connection_id=CONNECTION, credential=CREDENTIAL
    )
    assert plugin.PROVIDER_KEY == "productboard"
    assert isinstance(plugin.ADAPTER, ProductboardConnectorAdapter)


async def test_document_of_a_feature(space: Workspace) -> None:
    items = await space.sync(size=1)
    assert [item.title for item in items] == ["Shop", "Checkout", "Cards"]
    assert all(item.access.mode is ItemAccessMode.unknown for item in items)
    card = items[2]
    assert card.source_url == "https://acme.productboard.com/detail/3"
    assert card.updated_at == datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
    text = await space.text(card)
    for part in (
        "Type: Feature",
        "Path: Shop / Checkout",
        "Status: Planned",
        "Health: atRisk",
        "Progress: 75",
        "Timeframe: 2026-01-01 to 2026-03-31",
        "Teams: Apps, Payments",
        "Tags: money",
        "Effort: 12.50",
        "Pay\nBy & with card\ntoday",
    ):
        assert part in text
    assert "olga" not in text
    # The same bytes after a restart, read by id.
    space.adapter = ProductboardConnectorAdapter(transport=httpx.MockTransport(space.handle))
    assert await space.text(card) == text
    again = await space.sync()
    assert [item.content_hash for item in again] == [item.content_hash for item in items]
    delta = await space.sync(delta=True, size=2)
    assert [item.content_hash for item in delta] == [item.content_hash for item in items]


async def test_older_text_is_not_handed_out(space: Workspace) -> None:
    old = (await space.sync())[2]
    space.entities[uid(3)]["fields"]["description"] = "<p>new words</p>"
    new = (await space.sync())[2]
    assert new.content_hash != old.content_hash
    assert "new words" in await space.text(new)


async def test_planning_archived_and_types_of_the_workspace(space: Workspace) -> None:
    space.types = ["feature", "objective"]
    space.add(entity(7, "objective", "Grow"))
    space.add(entity(8, "feature", "Old", archived=True))
    assert [i.title for i in await space.sync()] == ["Cards", "Grow"]
    narrow = {**CREDENTIAL, "include_planning": False, "include_archived": True}
    titles = [i.title for i in await space.sync(narrow)]
    assert titles == ["Cards", "Old"]


async def test_notes_are_off_by_default_and_without_people(space: Workspace) -> None:
    space.notes[uid(20)] = {
        "id": uid(20),
        "type": "textNote",
        "fields": {"name": "Slow", "content": "<p>Too slow</p>", "tags": [{"name": "speed"}]},
    }
    space.notes[uid(21)] = {
        "id": uid(21),
        "type": "conversationNote",
        "fields": {
            "name": "Chat",
            "owner": {"email": "owner@example.test"},
            "content": [
                {"authorName": "Cara", "authorType": "customer", "content": "It breaks"},
                {"authorName": "Ann", "authorType": "agent", "content": "<p>Sorry</p>"},
                {"authorType": "agent", "content": ""},
                "junk",
            ],
        },
    }
    assert all(not i.provider_item_id.startswith("note:") for i in await space.sync())
    assert not any(r.url.path == "/v2/notes" for r in space.requests)
    notes = [i for i in await space.sync(NOTES) if i.provider_item_id.startswith("note:")]
    first, second = [await space.text(note, NOTES) for note in notes]
    assert "Too slow" in first and "Tags: speed" in first
    assert "Customer: It breaks\n\nAgent: Sorry" in second
    assert "Cara" not in second and "Ann" not in second and "owner" not in second
    space.adapter = ProductboardConnectorAdapter(transport=httpx.MockTransport(space.handle))
    assert await space.text(notes[1], NOTES) == second


async def test_path_when_the_listing_has_no_relationships(space: Workspace) -> None:
    del space.entities[uid(3)]["relationships"]
    parent = {"type": "parent", "target": {"id": uid(2)}}
    pages = {None: ([], "x?pageCursor=b"), "b": ([parent], None)}

    def answer(path: str, request: httpx.Request) -> httpx.Response | None:
        if path.endswith("/relationships"):
            assert request.url.params["type"] == "parent"
            return ok(*pages[request.url.params.get("pageCursor")])
        return None

    space.override = answer
    card = (await space.sync())[2]
    assert "Path: Shop / Checkout" in await space.text(card)


async def test_paginated_relationships_and_unreadable_parents(space: Workspace) -> None:
    space.entities[uid(3)]["relationships"] = {"data": [], "links": {"next": "x?pageCursor=b"}}
    space.override = lambda path, _: (
        httpx.Response(403) if path.endswith("/relationships") else None
    )
    card = (await space.sync())[2]
    assert "Path:" not in await space.text(card)


@pytest.mark.parametrize(
    "parent",
    [httpx.Response(404), httpx.Response(200, json={"data": None}), httpx.Response(308)],
)
async def test_hidden_parent_leaves_the_path_out(space: Workspace, parent: httpx.Response) -> None:
    space.types = ["feature"]
    space.override = lambda path, _: parent if path == f"entities/{uid(2)}" else None
    card = (await space.sync())[0]
    assert "Path:" not in await space.text(card)


async def test_parents_in_a_circle_end(space: Workspace) -> None:
    space.entities[uid(1)]["relationships"]["data"] = [{"type": "parent", "target": {"id": uid(2)}}]
    card = (await space.sync())[2]
    assert "Path: Shop / Checkout\n" in await space.text(card)


async def test_next_link_gives_only_its_cursor(space: Workspace) -> None:
    space.types = ["feature"]
    for number in (4, 5):
        space.add(entity(number, "feature", f"F{number}"))
    rows = [space.entities[uid(n)] for n in (3, 4, 5)]

    def answer(path: str, request: httpx.Request) -> httpx.Response | None:
        if path != "entities":
            return None
        if request.url.params.get("pageCursor") == "two":
            return ok(rows[2:])
        return ok(rows[:2], "https://evil.example.test/v2/entities?pageCursor=two")

    space.override = answer
    assert [i.title for i in await space.sync(size=1)] == ["Cards", "F4", "F5"]
    assert page_cursor({"links": "odd"}) is None
    with pytest.raises(ConnectorProviderUnavailableError):
        page_cursor({"links": {"next": "https://api.productboard.com/v2/notes"}})


async def test_many_empty_types_still_move_on(space: Workspace) -> None:
    space.types = [
        *("product", "component", "feature", "subfeature", "objective", "keyResult"),
        *("initiative", "releaseGroup", "release"),
    ]
    space.entities.clear()
    assert await space.sync(NOTES) == []


async def test_a_refused_type_is_passed_over(space: Workspace) -> None:
    space.override = lambda path, request: (
        httpx.Response(403) if request.url.params.get("type[]") == "component" else None
    )
    assert [i.title for i in await space.sync()] == ["Shop", "Cards"]
    space.override = lambda path, request: (
        httpx.Response(400) if request.url.params.get("type[]") == "feature" else None
    )
    assert [i.title for i in await space.sync()] == ["Shop", "Checkout"]


@pytest.mark.parametrize("path", ["entities", "entities/configurations"])
async def test_nothing_readable_ends_the_run(space: Workspace, path: str) -> None:
    space.override = lambda asked, _: httpx.Response(403) if asked == path else None
    with pytest.raises(ConnectorPermissionError):
        await space.sync()


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(429, headers={"Retry-After": "7"}), ConnectorRateLimitError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (httpx.Response(302), ConnectorProviderUnavailableError),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[1]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"links": {}}), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(space: Workspace, answer: httpx.Response, error: type) -> None:
    space.override = lambda path, _: answer if path == "entities" else None
    with pytest.raises(error):
        await space.sync()


async def test_no_types_timeout_size_and_missing_token(space: Workspace) -> None:
    space.types = []
    with pytest.raises(ConnectorProviderUnavailableError):
        await space.sync()

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    async with productboard_client(CREDENTIAL, httpx.MockTransport(broken)) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.get("entities")
    big = httpx.MockTransport(lambda _: httpx.Response(200, content=b" " * (MAX_ANSWER_BYTES + 1)))
    async with productboard_client(CREDENTIAL, big) as client:
        with pytest.raises(ProductboardRefusedError):
            await client.get("entities")
    with pytest.raises(ConnectorAuthError):
        async with productboard_client({}):
            pass


async def test_schema_in_several_pages(space: Workspace) -> None:
    def answer(path: str, request: httpx.Request) -> httpx.Response | None:
        if path != "entities/configurations":
            return None
        if request.url.params.get("pageCursor"):
            return ok([{"type": "feature"}])
        return ok([{"type": "product", "fields": None}], "x?pageCursor=2")

    space.override = answer
    assert [i.title for i in await space.sync()] == ["Shop", "Cards"]


async def test_only_confirmed_deletions(space: Workspace) -> None:
    kept = f"entity:{uid(3)}"
    unclear = f"entity:{uid(52)}"
    archived = space.add(entity(8, "feature", "Old", archived=True))
    release = space.add(entity(9, "release", "R"))
    missing = f"entity:{uid(99)}"
    refused = f"entity:{uid(50)}"
    wrong = f"entity:{uid(51)}"
    space.override = lambda path, _: (
        httpx.Response(403)
        if path == f"entities/{uid(50)}"
        else httpx.Response(400)
        if path == f"entities/{uid(52)}"
        else httpx.Response(200, json={"data": {}})
        if path == f"entities/{uid(51)}"
        else None
    )
    ids = (kept, archived, release, missing, refused, wrong, unclear, "junk", f"note:{uid(20)}")
    narrow = {**CREDENTIAL, "include_planning": False}
    assert await space.gone(*ids, credential=narrow) == {
        *(archived, release, missing, "junk", f"note:{uid(20)}"),
        # The sign-in works but may not read this any more: it must not stay readable.
        refused,
    }
    space.notes[uid(20)] = {"id": uid(20), "fields": {}}
    assert await space.gone(f"note:{uid(20)}", f"note:{uid(21)}", credential=NOTES) == {
        f"note:{uid(21)}"
    }


async def test_a_refused_position_starts_the_type_again_once(space: Workspace) -> None:
    space.types = ["feature"]
    asked: list[str | None] = []

    def answer(path: str, request: httpx.Request) -> httpx.Response | None:
        if path != "entities":
            return None
        asked.append(request.url.params.get("pageCursor"))
        if asked[-1]:
            return httpx.Response(400)
        return ok([space.entities[uid(3)]], "x?pageCursor=old")

    space.override = answer
    assert [i.title for i in await space.sync()] == ["Cards", "Cards"]
    assert asked == [None, "old", None, "old"]


async def test_a_position_of_other_settings_is_not_used(space: Workspace) -> None:
    async def page(credential: dict, cursor: dict) -> Any:
        return await space.adapter.list_items(
            organization_id=ORG,
            connection_id=CONNECTION,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=credential,
            cursor=cursor,
            page_size=50,
        )

    first = await page(NOTES, {})
    assert "note" in first.next_cursor["kinds"]
    again = await page(CREDENTIAL, first.next_cursor)
    assert again.items[0].title == "Shop" and "note" not in again.next_cursor["kinds"]


async def test_a_note_is_not_read_after_notes_are_off(space: Workspace) -> None:
    space.notes[uid(20)] = {"id": uid(20), "fields": {"name": "Slow", "content": "x"}}
    note = (await space.sync(NOTES))[-1]
    with pytest.raises(ConnectorContentError, match="not synced"):
        await space.text(note, CREDENTIAL)


def test_tables_key_results_and_half_emoji() -> None:
    scope = normalizer.Scope(uuid4(), uuid4())
    fields = {
        "name": "Sign-ups \ud83d",
        "description": "<table><tr><td>Plan</td><td>Price</td></tr></table>&#55357;",
        "progress": {"startValue": 0, "currentValue": "45.5"},
    }
    row = {"id": uid(1), "fields": fields}
    found = normalizer.entity_document(scope, row, kind="keyResult", path=[], custom={})
    assert found.item.title == "Sign-ups ?"
    assert "Measured: 45.5 (start 0, target unknown)" in found.text
    assert "Plan Price" in found.text


async def test_lost_sign_in_is_not_a_deletion(space: Workspace) -> None:
    space.override = lambda *_: httpx.Response(403)
    with pytest.raises(ConnectorPermissionError):
        await space.gone(f"entity:{uid(3)}")


async def test_download_of_odd_items(space: Workspace) -> None:
    async def read(item_id: str) -> Any:
        return await space.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=CREDENTIAL
        )

    assert await read("folder:1") is None
    assert await read("entity:../../members") is None
    with pytest.raises(ConnectorContentError):
        await read(f"entity:{uid(99)}")
    space.override = lambda *_: httpx.Response(200, json={"data": {"id": uid(1)}})
    with pytest.raises(ConnectorContentError):
        await read(f"entity:{uid(3)}")


async def test_long_text_is_read_again(space: Workspace) -> None:
    space.entities[uid(3)]["fields"]["description"] = "word " * 30_000
    card = (await space.sync())[2]
    before = len(space.requests)
    assert "word word" in await space.text(card)
    assert len(space.requests) > before


def test_settings_are_on_or_off() -> None:
    with pytest.raises(PermanentTaskError, match="include_notes"):
        parse_settings({"include_notes": "yes"})


def test_normalizer_edges() -> None:
    assert normalizer.plain(None) == ""
    assert normalizer.plain("<" * 200_000) == "<" * 200_000
    assert normalizer.relationships({"relationships": [{"type": "link"}, 3]}) == (
        [{"type": "link"}],
        False,
    )
    assert normalizer.parent_in([{"type": "parent", "target": {}}, {"type": "parent"}]) is None
    assert normalizer.parent_in([{"type": "link"}]) is None
    scope = normalizer.Scope(uuid4(), uuid4())
    row = {
        "id": uid(1),
        "fields": {
            "name": "[redacted]",
            "a": True,
            "b": False,
            "c": 7,
            "d": "[redacted]",
            "e": {"email": "x@example.test", "name": "X"},
            "f": {"other": 1},
            "g": [{"name": "z"}, {"name": "y"}, None],
            "timeframe": {},
        },
        "createdAt": "2026-01-01T00:00:00",
        "links": {"html": "https://[bad"},
    }
    custom = {key: "Same" for key in "abcdefg"}
    found = normalizer.entity_document(scope, row, kind="keyResult", path=[], custom=custom)
    assert found.item.title == "Untitled key result"
    assert found.item.source_url == normalizer.HOME_URL
    assert found.item.updated_at == datetime(2026, 1, 1, tzinfo=UTC)
    assert "Same: yes" in found.text and "Same (b): no" in found.text
    assert "Same (g): y, z" in found.text
    assert "x@example" not in found.text and "redacted" not in found.text
    for address in ("https://evil.test/x", "http://a.productboard.com/x"):
        note = normalizer.note_document(scope, {"id": uid(2), "links": {"html": address}})
        assert note.item.source_url == normalizer.HOME_URL
        assert note.item.updated_at.year == 1970


async def test_endless_pages_of_configurations_and_relationships_end(space: Workspace) -> None:
    space.types = ["feature"]
    space.entities[uid(1)]["fields"]["name"] = ""
    del space.entities[uid(3)]["relationships"]
    parent = {"type": "parent", "target": {"id": uid(2)}}

    def answer(path: str, _: httpx.Request) -> httpx.Response | None:
        if path == "entities/configurations":
            return ok([{"type": "feature"}], "x?pageCursor=again")
        if path == f"entities/{uid(3)}/relationships":
            return ok([], "x?pageCursor=again")
        return None

    space.override = answer
    assert "Path:" not in await space.text((await space.sync())[0])
    assert len(space.requests) < 30
    # A parent without a name is left out of the path.
    space.entities[uid(3)]["relationships"] = {"data": [parent], "links": {"next": None}}
    assert "Path: Checkout\n" in await space.text((await space.sync())[0])
