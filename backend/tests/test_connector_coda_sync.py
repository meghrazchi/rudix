"""Coda: listing, downloads, members, and sources."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.coda import client as client_module
from app.domains.connectors.providers.coda import walker as walker_module
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    download_item,
)
from tests.test_connector_coda_fake import IDS, Account

# -- listing -------------------------------------------------------------------------


async def test_contract() -> None:
    account = Account()
    await run_adapter_contract_suite(account.adapter, **IDS, credential=account.credential())


async def test_listing_is_stable_and_can_skip_rows() -> None:
    account = Account()
    first = await account.everything()
    again = await account.everything()
    assert {k: v.content_hash for k, v in first.items()} == {
        k: v.content_hash for k, v in again.items()
    }
    assert len(first) == 6
    only_pages = await account.everything(include_rows=False)
    assert {key.split(":")[0] for key in only_pages} == {"page"}


async def test_delta_asks_for_a_full_pass_at_the_end() -> None:
    account = Account()
    cursor: dict[str, Any] = {}
    for _ in range(20):
        page = await account.adapter.delta_sync(
            **IDS,
            external_source_id=None,
            provider_source_id=None,
            decrypted_credential=account.credential(),
            cursor=cursor,
            page_size=100,
        )
        assert page.full_pass_needed is not page.has_more
        if not page.has_more:
            break
        cursor = page.next_cursor or {}
    assert not page.has_more


async def test_folders_within_folders_and_a_workspace_of_choice() -> None:
    account = Account()

    def reply(request: httpx.Request) -> httpx.Response | None:
        path = request.url.path.removeprefix("/apis/v1/")
        if path == "folders/fl-alpha/children":
            child = {"id": "fl-child", "visibility": "visible"}
            hidden = {"id": "fl-hidden", "visibility": "restricted"}
            return httpx.Response(200, json={"items": [child, hidden]})
        if path == "folders/fl-child":
            return httpx.Response(200, json={"workspace": {"id": "ws-alpha"}})
        if path == "folders/fl-child/children":
            back = {"id": "fl-alpha", "visibility": "visible"}
            return httpx.Response(200, json={"items": [back]})
        if path == "docs" and request.url.params["folderId"] == "fl-child":
            return httpx.Response(200, json={"items": [{"id": account.service.plan}]})
        return None

    account.override = reply
    items = await account.everything(workspace_id="ws-alpha", sources=["folder:fl-alpha"])
    assert len(items) == 6
    assert "whoami" not in account.paths and "folders/fl-hidden" not in account.paths
    assert account.paths.count("folders/fl-alpha") == 1


@pytest.mark.parametrize(
    ("part", "body"),
    [
        ("docs/D-plan-alpha", {"workspaceId": "ws-other"}),
        ("folders/fl-alpha", {"workspace": {"id": "ws-other"}}),
        ("folders/fl-alpha", {}),
    ],
)
async def test_another_workspace_is_refused(part: str, body: dict[str, Any]) -> None:
    account = Account()
    account.body(part, body)
    with pytest.raises(ConnectorPermissionError, match="another workspace"):
        await account.everything()


async def test_a_token_without_a_workspace_is_not_used() -> None:
    account = Account()
    account.body("whoami", {"workspace": None})
    with pytest.raises(ConnectorProviderUnavailableError):
        await account.page()


async def test_deleted_docs_are_left_out_but_not_all_of_them() -> None:
    account = Account()
    both = ["doc:gone", f"doc:{account.service.plan}", "folder:fl-gone"]
    assert len(await account.everything(sources=both)) == 5
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await account.everything(sources=["doc:gone", "folder:fl-gone"])
    with pytest.raises(ConnectorPermissionError, match="None of the chosen"):
        await account.page(source="doc:gone")


async def test_a_refused_doc_ends_the_run() -> None:
    account = Account()
    for part in ("D-plan-alpha", "D-plan-alpha/pages", "grid-tasks/rows"):
        account.fail(part, 403)
        with pytest.raises(ConnectorPermissionError):
            await account.everything()


async def test_a_doc_or_table_deleted_on_the_way() -> None:
    account = Account()
    account.fail("grid-tasks", 404)
    assert len(await account.everything()) == 3
    account.override = lambda r: None
    page = await account.page()
    account.override = lambda r: httpx.Response(404) if account.service.plan in r.url.path else None
    account.adapter._memory.docs = ScopedMemory()  # a new worker
    rest = await account.page(page.next_cursor)
    assert all(account.service.team in item.provider_item_id for item in rest.items)


async def test_a_doc_over_the_size_limit_is_left_out() -> None:
    account = Account()
    account.body(
        "docs/D-plan-alpha", {"workspaceId": "ws-alpha", "docSize": {"overApiSizeLimit": True}}
    )
    assert {key.split(":")[1] for key in await account.everything()} == {account.service.team}


async def test_a_table_of_a_doc_without_tables_and_a_paged_table_list() -> None:
    account = Account()

    def reply(request: httpx.Request) -> httpx.Response | None:
        if request.url.path.endswith("/tables") and "pageToken" not in request.url.params:
            return httpx.Response(200, json={"items": [], "nextPageToken": "more"})
        if request.url.path.endswith("/tables"):
            return httpx.Response(200, json={"items": []})
        return None

    account.override = reply
    assert len(await account.everything()) == 3


@pytest.mark.parametrize("status", [403, 404])
async def test_unreadable_permissions_close_the_doc(status: int) -> None:
    account = Account()
    account.fail("acl/permissions", status)
    items = await account.everything()
    assert {item.access for item in items.values()} == {ItemAccess.unknown()}


@pytest.mark.parametrize("part", ["pages", "tables", "rows"])
async def test_a_refused_page_token_starts_the_list_again(part: str) -> None:
    account = Account()
    refusals = [1]

    def reply(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith(f"/{part}"):
            return None
        if part == "tables" and "pageToken" not in request.url.params:
            return httpx.Response(200, json={"items": [], "nextPageToken": "old"})
        if "pageToken" in request.url.params:
            if refusals:
                refusals.pop()
                return httpx.Response(400)
            if part == "tables":
                return httpx.Response(200, json={"items": []})
        return None

    account.override = reply
    account.service.add_item("third", "a third page makes a second page of the list")
    account.service.settings = {"sources": [f"doc:{account.service.plan}"]}
    account.service._page(account.service.plan, "More", "more")
    items = await account.everything()
    assert not refusals and len(items) >= 3


async def test_a_refused_first_page_is_an_error() -> None:
    account = Account()
    account.fail("/pages", 400)
    with pytest.raises(ConnectorProviderUnavailableError, match="does not let"):
        await account.everything()
    account.fail("fl-alpha/children", 400)
    with pytest.raises(ConnectorProviderUnavailableError, match="does not let"):
        await account.everything()


async def test_a_folder_list_starts_again() -> None:
    account = Account()
    calls: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response | None:
        if not request.url.path.endswith("/apis/v1/docs"):
            return None
        calls.append(request.url.params.get("pageToken", ""))
        if not calls[-1]:
            return httpx.Response(200, json={"items": [], "nextPageToken": "old"})
        return httpx.Response(400) if len(calls) == 2 else httpx.Response(200, json={"items": []})

    account.override = reply
    await account.everything()
    assert calls == ["", "old", "", "old"]


@pytest.mark.parametrize("limit", ["MAX_DOCS", "MAX_FOLDERS"])
async def test_too_much_is_refused(limit: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker_module, limit, 0)
    with pytest.raises(ConnectorPermissionError, match="too many"):
        await Account().everything()


async def test_long_rows_are_not_remembered(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walker_module, "MAX_REMEMBERED_CHARS", 0)
    account = Account()
    item = (await account.everything())[account.service.task]
    account.paths.clear()
    assert await download_item(account.adapter, item, account.credential()) is not None
    assert any("/rows/" in path for path in account.paths)


# -- downloads -----------------------------------------------------------------------


async def test_downloads() -> None:
    account = Account()
    items = await account.everything()
    credential = account.credential()
    for item_id, want in account.service.expected.items():
        account.paths.clear()
        content, name, mime = await download_item(account.adapter, items[item_id], credential)  # type: ignore[misc]
        assert all(part in content.decode() for part in want.text)
        assert name.endswith(".txt") and mime == "text/plain"
    # The row text of the listing was used once; then it is read again, the same.
    row = items[account.service.task]
    again = await download_item(account.adapter, row, credential)
    assert again is not None and any("/rows/" in path for path in account.paths)
    assert await download_item(account.adapter, row, credential) == again
    assert (
        await account.adapter.download_file_content(
            provider_item_id="other", mime_type=None, decrypted_credential=credential
        )
        is None
    )


async def test_a_download_brings_the_readers_of_now() -> None:
    account = Account()
    item = (await account.everything())[account.service.intro]
    account.service.restrict()
    download = await download_item(account.adapter, item, account.credential())
    assert {r.provider_id for r in download.access.readers} == {account.service.person("vera")}  # type: ignore[union-attr]


@pytest.mark.parametrize(
    ("kind", "part", "status", "body"),
    [
        ("page", "canvas-0-0", 404, None),
        ("page", "D-plan-alpha", 403, None),
        ("page", "canvas-0-0", 200, {"contentType": "embed"}),
        ("row", "i-grid-tasks-0", 404, None),
        ("row", "i-grid-tasks-0", 200, {"values": {}}),
    ],
)
async def test_an_item_that_cannot_be_read(
    kind: str, part: str, status: int, body: dict[str, Any] | None
) -> None:
    account = Account()
    account.override = lambda r: (
        httpx.Response(status, json=body or {}) if r.url.path.endswith(part) else None
    )
    item_id = account.service.intro if kind == "page" else account.service.task
    with pytest.raises(ConnectorContentError):
        await account.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type=None,
            decrypted_credential=account.credential(),
        )


# -- members and sources -------------------------------------------------------------


async def test_group_members() -> None:
    account = Account()
    asked = ["workspace:ws-alpha", "domain:partner.example.test", "grp-sales", "domain:"]
    found = await account.adapter.fetch_group_members(
        group_ids=asked, decrypted_credential=account.credential()
    )
    assert {g.group_id: len(g.members) for g in found} == {
        "workspace:ws-alpha": 4,
        "domain:partner.example.test": 1,
    }
    assert account.paths.count("workspaces/ws-alpha/users") == 1


@pytest.mark.parametrize(("status", "groups"), [(403, 0), (400, 0), (404, 1)])
async def test_members_that_cannot_be_read(status: int, groups: int) -> None:
    account = Account()
    account.fail("/users", status)
    found = await account.adapter.fetch_group_members(
        group_ids=["workspace:ws-alpha"],
        decrypted_credential=account.credential(workspace_id="ws-alpha"),
    )
    assert len(found) == groups and not any(group.members for group in found)


async def test_sources_folders_then_docs() -> None:
    account = Account()
    found: list[str] = []
    cursor = None
    for _ in range(5):
        page = await account.adapter.discover_sources(
            decrypted_credential=account.credential(workspace_id=""), cursor=cursor
        )
        found += [source.provider_source_id for source in page.sources]
        if not (cursor := page.next_cursor):
            break
    service = account.service
    assert found == [f"folder:{service.folder}", f"doc:{service.plan}", f"doc:{service.team}"]
    none = await account.adapter.discover_sources(
        decrypted_credential=account.credential(), query="nothing like it", cursor="odd"
    )
    assert none.sources == [] and none.next_cursor == "d:"


# -- paging and odd entries ------------------------------------------------------------


async def test_odd_entries_are_passed_over() -> None:
    account = Account()
    account.service.add_odd()
    account.service.add_sparse()
    both = [f"doc:{account.service.team}", "folder:fl-alpha"]
    keys = await account.everything(sources=both)
    assert not any("table-view" in key or "i-empty" in key for key in keys)


async def test_a_page_of_the_walk_takes_a_limited_number_of_steps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(walker_module, "MAX_STEPS", 1)
    account = Account()
    first = await account.page()
    assert first.items == [] and first.has_more
    assert len(await account.everything()) == 6


async def test_a_doc_deleted_between_two_pages() -> None:
    account = Account()
    page = await account.page()
    del account.service.docs_[account.service.plan]
    rest = await account.page(page.next_cursor)
    assert all(account.service.team in item.provider_item_id for item in rest.items)


async def test_a_list_of_too_many_pages(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_LIST_PAGES", 1)
    account = Account()
    account.body("/users", {"items": [], "nextPageToken": "more"})
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await account.adapter.fetch_group_members(
            group_ids=["workspace:ws-alpha"], decrypted_credential=account.credential()
        )


async def test_a_page_without_an_id_is_not_guessed() -> None:
    account = Account()
    account.body("/pages", {"items": [{"contentType": "canvas"}]})
    with pytest.raises(ConnectorProviderUnavailableError, match="left out an id"):
        await account.everything()


async def test_sources_page_by_page() -> None:
    account = Account()
    account.body("/folders", {"items": [], "nextPageToken": "a:b"})
    page = await account.adapter.discover_sources(decrypted_credential=account.credential())
    assert page.next_cursor == "f:a:b"
