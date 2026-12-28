"""Contentful through the adapter, against the simulated space."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.contentful.adapter import ContentfulConnectorAdapter
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    DeltaPage,
)
from tests.connector_simulation.providers.contentful import Contentful
from tests.connector_simulation.wire import Call

ORG, CONNECTION = str(uuid4()), str(uuid4())
Change = Any


class Space:
    """The simulated space behind the adapter; ``change`` may answer a call instead."""

    def __init__(self) -> None:
        self.service = Contentful("alpha")
        self.calls: list[httpx.Request] = []
        self.change: Change = None
        self.adapter = ContentfulConnectorAdapter(transport=httpx.MockTransport(self._reply))

    async def _reply(self, request: httpx.Request) -> httpx.Response:
        await request.aread()
        self.calls.append(request)
        if self.change and (answer := self.change(request)) is not None:
            return answer
        return self.service.answer(Call.of(request))

    def credential(self, **settings: Any) -> dict[str, Any]:
        return {
            "service_account_json": self.service.key_fields(),
            "connection_scope": "one",
            **self.service.settings,
            **settings,
        }

    def _call(self, settings: dict[str, Any], cursor: dict) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": self.credential(**settings),
            "cursor": cursor,
            "page_size": 2,
        }

    async def full(self, **settings: Any) -> tuple[list[Any], dict]:
        items: list[Any] = []
        cursor: dict = {}
        for _ in range(50):
            page = await self.adapter.list_items(**self._call(settings, cursor))
            items += page.items
            if not page.has_more:
                return items, cursor
            assert page.next_cursor is not None
            cursor = page.next_cursor
        raise AssertionError("the listing does not end")

    async def delta(self, cursor: dict, **settings: Any) -> tuple[list[Any], DeltaPage]:
        items: list[Any] = []
        for _ in range(50):
            page = await self.adapter.delta_sync(**self._call(settings, cursor))
            items += page.items
            assert page.next_cursor is not None
            cursor = page.next_cursor
            if not page.has_more:
                return items, page
        raise AssertionError("the changes do not end")

    async def text(self, item_id: str, **settings: Any) -> tuple[bytes, str, str]:
        content = await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type=None,
            decrypted_credential=self.credential(**settings),
        )
        assert content is not None
        return content


def path(request: httpx.Request) -> str:
    return request.url.path.rpartition("/")[2]


def ids(items: list[Any]) -> list[str]:
    return sorted(item.provider_item_id for item in items)


async def test_full_pass_and_texts_match() -> None:
    space = Space()
    items, _ = await space.full()
    assert ids(items) == sorted(space.service.expected)
    for item in items:
        content, _name, mime = await space.text(item.provider_item_id)
        assert item.access == ItemAccess.unknown()
        if mime == "text/plain" and item.provider_item_id.startswith("entry:"):
            assert item.title in content.decode()
    assert (await space.full())[0][0].content_hash == items[0].content_hash
    opened, _ = await space.full(open_to_all_members=True)
    assert {item.access for item in opened} == {ItemAccess.public()}


async def test_a_change_of_the_chosen_types_changes_the_documents() -> None:
    space = Space()
    entries = space.service.entries
    entries["author1"]["fields"]["bio"] = "private note"
    every = ["faq", "page", "author"]
    before, cursor = await space.full(content_type_ids=every)
    text, _, _ = await space.text("entry:page1", content_type_ids=every)
    assert "private note" in text.decode()
    changed, page = await space.delta(cursor, content_type_ids=["faq", "page"])
    assert page.full_pass_needed
    old = {item.provider_item_id: item.content_hash for item in before}
    new = {item.item.provider_item_id: item.item.content_hash for item in changed}
    assert new["entry:page1"] != old["entry:page1"] and new["entry:faq2"] == old["entry:faq2"]
    text, _, _ = await space.text("entry:page1", content_type_ids=["faq", "page"])
    assert "private note" not in text.decode() and "Ada alpha" in text.decode()


async def test_changes() -> None:
    space = Space()
    _, cursor = await space.full()
    quiet, page = await space.delta(cursor)
    assert not quiet and not page.full_pass_needed
    space.service.delete()
    space.service.edit()
    changed, page = await space.delta(page.next_cursor or {})
    gone = [item.provider_item_id for item in changed if item.is_deleted]
    assert gone == ["entry:faq3"] and not page.full_pass_needed
    assert "entry:faq2" in [item.provider_item_id for item in changed if item.item]


async def test_a_removal_alone_needs_no_listing() -> None:
    space = Space()
    _, cursor = await space.full()
    space.service.removed.append(("DeletedAsset", "old"))
    changed, page = await space.delta(cursor)
    assert [(item.provider_item_id, item.is_deleted) for item in changed] == [("asset:old", True)]
    assert not page.has_more and not page.full_pass_needed


async def test_many_removals_are_left_to_a_full_pass() -> None:
    space = Space()
    _, cursor = await space.full()
    space.service.removed += [("DeletedEntry", f"x{n}") for n in range(25)]
    changed, page = await space.delta(cursor)
    assert not changed and page.full_pass_needed


async def test_a_lost_position_asks_for_a_full_pass() -> None:
    space = Space()
    _, cursor = await space.full()

    def refuse(request: httpx.Request) -> httpx.Response | None:
        if path(request) == "sync" and "sync_token" in request.url.params:
            return httpx.Response(400, json={"message": "invalid token"})
        return None

    space.change = refuse
    changed, page = await space.delta(cursor)
    assert not changed and page.full_pass_needed


async def test_without_a_list_of_removals_a_change_ends_in_a_full_pass() -> None:
    space = Space()
    space.change = lambda request: httpx.Response(404) if path(request) == "sync" else None
    _, cursor = await space.full()
    quiet, page = await space.delta(cursor)
    assert not quiet and not page.full_pass_needed
    space.service.delete()
    changed, page = await space.delta(cursor)
    assert changed and page.full_pass_needed


async def test_new_settings_or_no_cursor_list_everything_again() -> None:
    space = Space()
    _, cursor = await space.full()
    changed, page = await space.delta(cursor, open_to_all_members=True)
    assert page.full_pass_needed
    assert {item.item.access for item in changed} == {ItemAccess.public()}
    again, page = await space.delta({})
    assert page.full_pass_needed and len(again) == len(space.service.expected)


async def test_removals_are_read_over_pages() -> None:
    space = Space()
    _, cursor = await space.full()

    def paged(request: httpx.Request) -> httpx.Response | None:
        token = request.url.params.get("sync_token")
        if path(request) != "sync" or token == "second":
            return None
        row = {"sys": {"type": "DeletedEntry", "id": "a"}}
        other = {"sys": {"type": "Entry", "id": "b"}}
        return httpx.Response(
            200, json={"items": [row, other], "nextPageUrl": "?sync_token=second"}
        )

    space.change = lambda request: (
        httpx.Response(200, json={"items": [], "nextSyncUrl": "?sync_token=third"})
        if request.url.params.get("sync_token") == "second"
        else paged(request)
    )
    changed, _ = await space.delta(cursor)
    assert [item.provider_item_id for item in changed] == ["entry:a"]


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ({"items": []}, "where changes end"),
        ({"items": [], "nextPageUrl": "?sync_token=again"}, None),
    ],
)
async def test_a_broken_change_list(answer: dict, said: str | None) -> None:
    space = Space()
    _, cursor = await space.full()
    space.change = lambda r: httpx.Response(200, json=answer) if path(r) == "sync" else None
    if said:
        with pytest.raises(ConnectorProviderUnavailableError, match=said):
            await space.delta(cursor)
    else:
        _, page = await space.delta(cursor)
        assert page.full_pass_needed


async def test_a_count_is_needed() -> None:
    space = Space()
    space.change = lambda r: (
        httpx.Response(200, json={"items": []}) if path(r) == "entries" else None
    )
    with pytest.raises(ConnectorProviderUnavailableError, match="how much"):
        await space.full()


async def test_a_removal_elsewhere_removes_nothing_here() -> None:
    """The list of removals covers all environments of a space."""
    space = Space()
    _, cursor = await space.full()
    space.service.removed += [("DeletedEntry", space.service.first), ("DeletedEntry", "gone")]
    changed, page = await space.delta(cursor)
    assert [item.provider_item_id for item in changed] == ["entry:gone"]
    assert page.full_pass_needed


async def test_an_unclear_check_of_removals_removes_nothing() -> None:
    space = Space()
    _, cursor = await space.full()
    space.service.removed.append(("DeletedEntry", "x"))
    space.change = lambda r: httpx.Response(400, json={}) if "sys.id[in]" in r.url.params else None
    changed, page = await space.delta(cursor)
    assert not changed and page.full_pass_needed


@pytest.mark.parametrize(
    ("row", "gone"),
    [({"type": "DeletedEntry", "id": "a", "revision": "1"}, ["entry:a"]), ({"kind": "?"}, [])],
)
async def test_the_shape_of_a_removal(row: dict, gone: list[str]) -> None:
    space = Space()
    _, cursor = await space.full()
    answer = {"items": [row], "nextSyncUrl": "?sync_token=third"}
    space.change = lambda r: httpx.Response(200, json=answer) if path(r) == "sync" else None
    changed, page = await space.delta(cursor)
    assert [item.provider_item_id for item in changed] == gone
    assert page.full_pass_needed is not bool(gone)


@pytest.mark.parametrize("status", [403, 404])
async def test_a_refused_list_of_removals_is_not_the_end(status: int) -> None:
    space = Space()
    _, cursor = await space.full()
    space.change = lambda r: httpx.Response(status) if path(r) == "sync" else None
    _, page = await space.delta(cursor)
    assert page.full_pass_needed


async def test_content_that_left_without_a_word_needs_a_full_pass() -> None:
    space = Space()
    _, cursor = await space.full()
    space.service.delete()
    space.service.removed.clear()
    _, page = await space.delta(cursor)
    assert page.full_pass_needed
    _, page = await space.delta({**cursor, "stamp": "odd"})
    assert page.full_pass_needed


async def test_a_file_that_is_no_longer_taken_leaves() -> None:
    space = Space()
    _, cursor = await space.full()
    space.service._asset("plan", "plan.png", b"an image now", expected=False)
    changed, page = await space.delta(cursor)
    assert "asset:plan" not in [item.provider_item_id for item in changed]
    assert page.full_pass_needed
    # An image that was there before is no reason for one.
    space.service.edit()
    _, page = await space.delta(page.next_cursor or {})
    assert not page.full_pass_needed


async def test_an_unknown_language_is_said_plainly() -> None:
    space = Space()
    with pytest.raises(ConnectorPermissionError, match="language"):
        await space.full(locale="fr-FR")
    with pytest.raises(ConnectorPermissionError, match="language"):
        await space.delta({}, locale="fr-FR")
    items, _ = await space.full(locale="de-DE")
    assert items


def listing(answer: Any) -> Change:
    def change(request: httpx.Request) -> httpx.Response | None:
        if path(request) == "entries" and {"cursor", "pageNext"} & set(request.url.params):
            return answer(request)
        return None

    return change


async def test_a_large_answer_is_asked_in_smaller_pages() -> None:
    space = Space()
    space.change = listing(
        lambda r: (
            httpx.Response(400, json={"message": "Response size too big"})
            if r.url.params["limit"] != "1"
            else None
        )
    )
    items, _ = await space.full()
    assert ids(items) == sorted(space.service.expected)
    space.change = listing(lambda _: httpx.Response(400, json={"message": "Response size too big"}))
    with pytest.raises(ConnectorContentError):
        await space.full()


async def test_a_lost_cursor_starts_the_listing_again_once() -> None:
    space = Space()
    refused: list[int] = []

    def once(request: httpx.Request) -> httpx.Response | None:
        if "pageNext" in request.url.params and not refused:
            refused.append(1)
            return httpx.Response(400, json={"message": "expired"})
        return None

    space.change = listing(once)
    items, _ = await space.full()
    assert set(ids(items)) == set(space.service.expected)
    space.change = listing(
        lambda r: httpx.Response(400, json={}) if "pageNext" in r.url.params else None
    )
    with pytest.raises(ConnectorContentError):
        await space.full()


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ({"items": []}, "where the list ends"),
        ({"items": [], "pages": {"next": "/entries?cursor=true"}}, "no readable next"),
    ],
)
async def test_a_listing_never_ends_early(answer: dict, said: str) -> None:
    space = Space()
    space.change = listing(lambda _: httpx.Response(200, json=answer))
    with pytest.raises(ConnectorProviderUnavailableError, match=said):
        await space.full()


async def test_chosen_types_that_are_gone() -> None:
    space = Space()
    items, _ = await space.full(content_type_ids=["faq", "gone"], include_assets=False)
    assert ids(items) == ["entry:faq2", "entry:faq3", "entry:faq4"]
    with pytest.raises(ConnectorPermissionError, match="Choose again"):
        await space.full(content_type_ids=["gone"])
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        await space.full(content_type_ids=[])


@pytest.mark.parametrize(
    ("item_id", "settings"),
    [
        ("folder:x", {}),
        ("entry:a,b", {}),
        ("entry:nobody", {}),
        ("entry:author1", {}),
        ("asset:photo", {}),
        ("asset:plan", {"max_file_size_mb": 1}),
    ],
)
async def test_what_cannot_be_read(item_id: str, settings: dict) -> None:
    space = Space()
    if settings:
        big = b"x" * 1_100_000
        space.change = lambda r: (
            httpx.Response(200, content=big) if r.url.host.startswith("assets") else None
        )
    with pytest.raises(ConnectorContentError):
        await space.text(item_id, **settings)


async def test_sources_and_contract() -> None:
    space = Space()
    found = await space.adapter.discover_sources(
        decrypted_credential=space.credential(), query="pa"
    )
    assert [(one.provider_source_id, one.name) for one in found.sources] == [("page", "Page")]
    assert found.next_cursor is None
    await run_adapter_contract_suite(
        space.adapter,
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=space.credential(),
    )
