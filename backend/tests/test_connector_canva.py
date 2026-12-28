"""Canva connector: listing, deltas, access, settings, and discovery."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.canva import walker
from app.domains.connectors.providers.canva.config import folder_of_link, parse_config
from app.domains.connectors.providers.canva.discovery import ALL_PROJECTS
from app.domains.connectors.providers.canva.normalizer import EPOCH, parse_time
from app.domains.connectors.providers.canva.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.canva.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_canva_fake import (
    CONN,
    ORG,
    FakeCanva,
    credential,
    design,
    folder,
    full_pass,
    pass_over,
)

_ITEMS = "/rest/v1/folders/top/items"


async def test_contract_and_closed_access() -> None:
    fake = FakeCanva()
    await run_adapter_contract_suite(
        fake.adapter(), organization_id=ORG, connection_id=CONN, credential=credential()
    )
    items, _ = await full_pass(fake)
    assert {item.provider_item_id for item in items} == {"d1", "d2", "d3"}
    assert {item.access for item in items} == {ItemAccess.unknown()}
    assert {item.visibility.value for item in items} == {"restricted"}
    titles = {item.provider_item_id: item.title for item in items}
    assert titles["d2"] == "Untitled design"
    assert PROVIDER_KEY == REGISTRATION.key and ADAPTER is not None
    assert all(r.url.host == "api.canva.com" for r in fake.requests)


async def test_delta_reports_only_changes_and_hashes_are_stable() -> None:
    fake = FakeCanva()
    first, cursor = await full_pass(fake)
    again, _ = await full_pass(fake)
    assert [i.content_hash for i in first] == [i.content_hash for i in again]

    same, page = await pass_over(fake.adapter(), credential(), cursor=cursor, delta=True)
    assert same == []
    assert page.next_cursor == cursor

    fake.folders["top"] = [folder("sub"), design("d1", at=200), design("d4")]
    fake.folders["sub"] = [design("d3", title="Renamed")]
    changed, page = await pass_over(fake.adapter(), credential(), cursor=cursor, delta=True)
    found = {c.provider_item_id: c for c in changed}
    assert set(found) == {"d1", "d2", "d3", "d4"}
    assert found["d2"].is_deleted
    assert found["d3"].item.title == "Renamed"
    old = {i.provider_item_id: i.content_hash for i in first}
    assert found["d3"].item.content_hash == old["d3"]
    assert found["d1"].item.content_hash != old["d1"]
    assert set(page.next_cursor["seen"]) == {"d1", "d3", "d4"}


async def test_many_missing_designs_ask_for_a_full_pass() -> None:
    fake = FakeCanva()
    fake.folders["top"] = [design(f"x{n}") for n in range(30)]
    _, cursor = await full_pass(fake)
    fake.folders["top"] = []
    changed, page = await pass_over(fake.adapter(), credential(), cursor=cursor, delta=True)
    assert changed == [] and page.full_pass_needed


async def test_changed_settings_and_cursors() -> None:
    fake = FakeCanva()
    _, cursor = await full_pass(fake)
    other = credential(folder_ids=["sub"])
    _, page = await pass_over(fake.adapter(), other, cursor=cursor, delta=True)
    assert page.full_pass_needed
    with pytest.raises(ConnectorContentError, match="changed during the sync"):
        await pass_over(fake.adapter(), other, cursor=cursor)


async def test_empty_folders_do_not_end_a_step_and_folders_are_read_once() -> None:
    fake = FakeCanva()
    names = [f"e{n}" for n in range(14)]
    fake.folders = {"top": [folder(n) for n in names] + [folder("top")], "sub": []}
    fake.folders.update({name: [] for name in names})
    fake.folders["e13"] = [design("d9"), design("d9"), {"type": "image"}]
    items, _ = await full_pass(fake, credential(folder_ids=["top", "https://canva.com/folder/top"]))
    assert [i.provider_item_id for i in items] == ["d9"]
    asked = [r.url.path for r in fake.requests]
    assert asked.count(_ITEMS) == 8  # its pages, not the folder again


async def test_lost_folders() -> None:
    fake = FakeCanva()
    del fake.folders["sub"]
    items, _ = await full_pass(fake)
    assert {i.provider_item_id for i in items} == {"d1", "d2"}
    del fake.folders["top"]
    with pytest.raises(ConnectorPermissionError, match="chosen Canva folder"):
        await full_pass(fake)


async def test_a_paging_token_that_ran_out_reads_the_folder_again() -> None:
    fake = FakeCanva()
    handle = fake.handle
    stale: set[str] = set()

    def strict(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("continuation") in stale:
            return httpx.Response(400, json={"code": "bad_query_params"})
        return handle(request)

    fake.handle = strict  # type: ignore[method-assign]
    adapter = fake.adapter()
    args: dict[str, Any] = {
        "organization_id": ORG,
        "connection_id": CONN,
        "external_source_id": str(uuid4()),
        "provider_source_id": "top",
        "decrypted_credential": credential(),
        "page_size": 1,
    }
    page = await adapter.list_items(cursor={}, **args)
    assert page.next_cursor["at"] == ["top", "2", False]
    stale.add("2")
    # The folder is read once more from its start.
    stale.clear()
    stale.add("2")
    cursor = page.next_cursor
    fake.folders["top"].insert(0, design("d0"))
    again = await adapter.list_items(cursor=cursor, **args)
    assert [item.provider_item_id for item in again.items] == ["d0"]
    assert again.next_cursor["at"] == ["top", "1", True]
    # A second refusal of a token in the same folder is an error, never a loop.
    stale.add("1")
    with pytest.raises(ConnectorContentError):
        await adapter.list_items(cursor=again.next_cursor, **args)


@pytest.mark.parametrize(
    "answer",
    [
        {"items": None},
        {"items": [1]},
        {"items": [{"type": "design", "design": {}}]},
        {"items": [{"type": "folder"}]},
        {"items": [], "continuation": 5},
    ],
)
async def test_unreadable_listings_never_look_empty(answer: dict[str, Any]) -> None:
    fake = FakeCanva()
    fake.override[_ITEMS] = httpx.Response(200, json=answer)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake)


async def test_a_repeated_paging_token_is_an_error() -> None:
    fake = FakeCanva()
    fake.override[_ITEMS] = httpx.Response(200, json={"items": [], "continuation": "again"})
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats"):
        await full_pass(fake)


@pytest.mark.parametrize(
    ("status", "code", "error"),
    [
        (401, "invalid_access_token", ConnectorAuthError),
        (403, "missing_scope", ConnectorPermissionError),
        (429, "too_many_requests", ConnectorRateLimitError),
        (500, "", ConnectorProviderUnavailableError),
        (302, "", ConnectorProviderUnavailableError),
        (400, "invalid_field", ConnectorContentError),
    ],
)
async def test_error_table(status: int, code: str, error: type[Exception]) -> None:
    fake = FakeCanva()
    fake.override[_ITEMS] = httpx.Response(status, json={"code": code})
    with pytest.raises(error):
        await full_pass(fake)


async def test_wait_times_and_broken_answers() -> None:
    fake = FakeCanva()
    for answer, seconds in (
        (httpx.Response(429, json={"code": "quota_exceeded"}), 3600),
        (httpx.Response(429, text="x", headers={"Retry-After": "7"}), 7),
        (httpx.Response(429, json=[1]), 60),
    ):
        fake.override[_ITEMS] = answer
        with pytest.raises(ConnectorRateLimitError) as caught:
            await full_pass(fake)
        assert caught.value.retry_after_seconds == seconds
    for answer in (httpx.Response(200, text="<html>"), httpx.Response(200, json=[1])):
        fake.override[_ITEMS] = answer
        with pytest.raises(ConnectorProviderUnavailableError):
            await full_pass(fake)


async def test_network_failures_and_missing_token() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    fake = FakeCanva()
    fake.handle = broken  # type: ignore[method-assign]
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake)
    with pytest.raises(ConnectorAuthError):
        await full_pass(FakeCanva(), credential(access_token=""))


async def test_an_oversized_listing_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.canva.client.MAX_ANSWER_BYTES", 10)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(FakeCanva())


async def test_too_many_designs_or_folders(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker, "MAX_DESIGNS", 1)
    with pytest.raises(ConnectorContentError, match="designs"):
        await full_pass(FakeCanva())
    monkeypatch.setattr(walker, "MAX_SUBFOLDERS", 1)
    with pytest.raises(ConnectorContentError, match="folders"):
        await full_pass(FakeCanva())


@pytest.mark.parametrize(
    "settings",
    [
        {"folder_ids": "top"},
        {"folder_ids": []},
        {"folder_ids": ["../x"]},
        {"folder_ids": [f"f{n}" for n in range(101)]},
        {"folder_ids": ["top"], "max_file_size_mb": 0},
        {"folder_ids": ["top"], "max_file_size_mb": True},
        {"folder_ids": ["top"], "max_file_size_mb": 51},
    ],
)
def test_bad_settings(settings: dict[str, Any]) -> None:
    with pytest.raises(ConnectorContentError):
        parse_config(settings, None)


def test_links_and_times() -> None:
    assert folder_of_link("https://www.canva.com/folder/FAF1/") == "FAF1"
    assert folder_of_link("https://evil.example/folder/FAF1") is None
    assert folder_of_link("https://[") is None
    assert parse_time(None) == EPOCH == parse_time(True) == parse_time(1e30)


async def test_discovery() -> None:
    fake = FakeCanva()
    fake.folders["root"].append({"type": "folder"})
    adapter = fake.adapter()
    page = await adapter.discover_sources(decrypted_credential=credential(), page_size=1)
    assert [s.name for s in page.sources] == [ALL_PROJECTS, "Product"]
    page = await adapter.discover_sources(
        decrypted_credential=credential(), cursor=page.next_cursor, query="market"
    )
    assert [s.provider_source_id for s in page.sources] == ["other"]
    assert page.next_cursor is None
    linked = await adapter.discover_sources(
        decrypted_credential=credential(), query="https://www.canva.com/folder/FAFshared"
    )
    assert [(s.provider_source_id, s.name) for s in linked.sources] == [("FAFshared", "Shared")]
    fake.override["/rest/v1/folders/no"] = httpx.Response(404)
    with pytest.raises(ConnectorPermissionError):
        await adapter.discover_sources(
            decrypted_credential=credential(), query="https://canva.com/folder/no"
        )
    fake.override["/rest/v1/folders/root/items"] = httpx.Response(200, json={})
    with pytest.raises(ConnectorProviderUnavailableError):
        await adapter.discover_sources(decrypted_credential=credential())
