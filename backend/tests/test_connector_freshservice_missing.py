"""Freshservice connector: missing articles, large answers, long lists, and large categories."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.freshservice import client as client_module
from app.domains.connectors.providers.freshservice.client import freshservice_client
from app.domains.connectors.providers.freshservice.config import parse_settings
from app.domains.connectors.providers.freshservice.tickets import ticket_page
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorRateLimitError,
    Download,
    MissingItem,
)
from tests.test_connector_freshservice_support import (
    TICKETS,
    FakeFreshservice,
    article,
    category,
    credential,
    delta,
    folder,
    full,
    ticket,
)

Route = Callable[[str, dict[str, str]], httpx.Response]


@pytest.fixture
def desk() -> FakeFreshservice:
    return FakeFreshservice()


def patched(
    desk: FakeFreshservice,
    monkeypatch: pytest.MonkeyPatch,
    change: Callable[[str, dict[str, str], Route], httpx.Response | None],
) -> None:
    original = desk.route
    monkeypatch.setattr(
        desk, "route", lambda path, query: change(path, query, original) or original(path, query)
    )


async def test_an_article_that_slips_past_the_pages_stays(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Article 1 is deleted after the first page, so article 3 moves up to it."""
    desk.articles = {n: article(n) for n in range(1, 6)}
    adapter = desk.adapter()
    _, cursor = await full(adapter, credential(), page_size=2)

    def shift(path: str, query: dict[str, str], original: Route) -> httpx.Response | None:
        if path == "/solutions/articles" and query["page"] == "2":
            desk.articles.pop(1, None)
        return None

    patched(desk, monkeypatch, shift)
    _, removed, cursor, _ = await delta(adapter, credential(), cursor, page_size=2)
    assert removed == set() and cursor["known"] == [1, 2, 3, 4, 5]
    _, removed, cursor, _ = await delta(adapter, credential(), cursor, page_size=2)
    assert removed == {"article:1"} and cursor["known"] == [2, 3, 4, 5]


async def test_missing_articles_are_read_by_id(desk: FakeFreshservice) -> None:
    desk.folders.update({n: folder(n) for n in (22, 23, 24)})
    desk.articles = {n: article(n) for n in range(1, 41)}
    desk.articles.update({n: article(n, folder=22) for n in (41, 42)})
    desk.articles[43] = article(43, folder=23)
    _, cursor = await full(desk.adapter(), credential())
    # Not listed any more: two in a folder that is left out of the list, which still opens,
    # one in a folder that is closed now, and others for reasons of their own.
    desk.listed = [20, 21, 24]
    denied = httpx.Response(403, json={"code": "folder_access_denied"})
    desk.fail["/solutions/folders/23"] = denied
    for number in range(1, 9):
        desk.articles[number] = article(number, folder=22)
    desk.articles[1]["status"] = 1
    desk.articles[2]["folder_id"] = None
    del desk.articles[3]
    desk.fail["/solutions/articles/4"] = denied
    desk.fail["/solutions/articles/5"] = httpx.Response(403, json={"code": "access_denied"})

    _, removed, after, full_needed = await delta(desk.adapter(), credential(), cursor)

    gone = {1, 2, 3, 4, 43}
    assert removed == {f"article:{number}" for number in gone} and not full_needed
    assert after["known"] == [n for n in range(1, 44) if n not in gone]
    found = await desk.adapter().find_gone(
        items=[MissingItem(f"article:{n}", "wiki_page") for n in (*range(1, 9), 41, 43)],
        provider_source_id=None,
        decrypted_credential=credential(),
    )
    assert found == removed


async def test_articles_in_a_folder_in_the_trash_are_gone(desk: FakeFreshservice) -> None:
    _, cursor = await full(desk.adapter(), credential())
    desk.folders[21]["deleted"] = True
    _, removed, _, _ = await delta(desk.adapter(), credential(), cursor)
    assert removed == {"article:2"}


@pytest.mark.parametrize("last", [False, True])
async def test_one_article_too_large_does_not_end_the_run(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch, last: bool
) -> None:
    desk.articles = {n: article(n) for n in range(1, 66)}
    _, cursor = await full(desk.adapter(), credential())
    large = 65 if last else 34
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 20_000)
    desk.articles[large] = article(large, description="x" * 20_001)

    items, _ = await full(desk.adapter(), credential())
    assert set(items) == {f"article:{n}" for n in range(1, 66) if n != large}
    changed, removed, cursor, _ = await delta(desk.adapter(), credential(), cursor)
    assert set(changed) == set(items) and removed == set()
    assert large in cursor["known"]
    sizes = {
        r.url.params["per_page"] for r in desk.requests if r.url.path.endswith("solutions/articles")
    }
    assert sizes == {"30", "10", "1"}


async def test_more_than_five_thousand_tickets(desk: FakeFreshservice) -> None:
    desk.tickets = {n: ticket(n) for n in range(1, 5021)}
    settings = parse_settings(credential(**TICKETS))
    since = "2026-01-01T00:00:00Z"
    async with freshservice_client(settings.account, httpx.MockTransport(desk.handle)) as client:
        rows, more = await ticket_page(client, settings, since, 5000, 10)
        assert [row["id"] for row in rows] == list(range(5001, 5011)) and more
        for row in desk.tickets.values():
            row["spam"] = True
        rows, more = await ticket_page(client, settings, since, 0, 100, only="spam")
        assert len(rows) == 100 and more


async def test_a_large_category_is_read_over_several_waits(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seven requests a minute: without what was read before, the download would never end."""
    desk.folders = {n: folder(n) for n in range(20, 35)}
    left = [0]

    def limited(path: str, query: dict[str, str], original: Route) -> httpx.Response | None:
        if left[0] == 0:
            return httpx.Response(429, headers={"retry-after": "60"})
        left[0] -= 1
        return None

    patched(desk, monkeypatch, limited)
    adapter = desk.adapter()
    waits = 0
    found: Any = None
    while found is None and waits < 20:
        left[0] = 7
        try:
            found = await adapter.download_file_content(
                provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
            )
        except ConnectorRateLimitError:
            waits += 1
    assert isinstance(found, Download) and found.access.mode is ItemAccessMode.public_in_source
    asked = [r.url.path for r in desk.requests if r.url.path.endswith("/sub-folders")]
    assert len(set(asked)) == 15


async def test_long_lists_of_deleted_and_spam_tickets_are_read_to_the_end(
    desk: FakeFreshservice,
) -> None:
    creds = credential(**TICKETS, include_articles=False)
    desk.tickets = {n: ticket(n, updated="2999-01-01T00:00:00Z") for n in range(1, 301)}
    _, cursor = await full(desk.adapter(), creds)
    for number in range(150, 169):
        desk.tickets[number]["deleted"] = True
    for number in range(1000, 1201):
        gone = {"updated": "2999-01-01T00:00:00Z", "deleted": True}
        desk.tickets[number] = ticket(number, **gone)
    _, removed, _, _ = await delta(desk.adapter(), creds, cursor)
    assert removed == {f"ticket:{number}" for number in range(150, 169)}


@pytest.mark.parametrize("portals", [None, "1", "missing"])
async def test_a_category_that_names_no_portal_is_not_open_to_everyone(
    desk: FakeFreshservice, portals: object
) -> None:
    """Unproven, so agents only; a folder for departments then has no readers at all."""
    desk.categories = [category(10, visible_in_portals=portals)]
    if portals == "missing":
        del desk.categories[0]["visible_in_portals"]
    desk.folders[22] = folder(22, 4, department_ids=[40])
    desk.articles[5] = article(5, folder=22)

    items, _ = await full(desk.adapter(), credential())
    download = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )

    def names(access: ItemAccess | None) -> list[str]:
        assert access is not None and access.mode is ItemAccessMode.restricted
        return [reader.provider_id for reader in access.readers]

    assert names(items["article:1"].access) == ["agents:2"]
    assert names(items["article:5"].access) == []
    assert isinstance(download, Download) and names(download.access) == ["agents:2"]


@pytest.mark.parametrize("large", [5, 17, 25])
async def test_one_ticket_too_large_does_not_end_the_run(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch, large: int
) -> None:
    creds = credential(**TICKETS, include_articles=False)
    later = {"updated": "2999-01-01T00:00:00Z"}
    desk.tickets = {n: ticket(n, **later) for n in range(1, 26)}
    _, cursor = await full(desk.adapter(), creds)
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 20_000)
    desk.tickets[large]["description_text"] = "x" * 20_001
    others = {f"ticket:{n}" for n in range(1, 26) if n != large}

    items, _ = await full(desk.adapter(), creds)
    assert set(items) == others
    gone = await desk.adapter().find_gone(
        items=[MissingItem(f"ticket:{large}", "issue")],
        provider_source_id=None,
        decrypted_credential=creds,
    )
    assert gone == set()
    changed, removed, after, full_needed = await delta(desk.adapter(), creds, cursor)
    assert set(changed) == others and removed == set() and not full_needed
    assert after["tickets"] == list(range(1, 26))


async def test_large_deleted_tickets_are_read_in_smaller_pages(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = credential(**TICKETS, include_articles=False)
    later = {"updated": "2999-01-01T00:00:00Z"}
    desk.tickets = {n: ticket(n, **later) for n in range(1, 121)}
    _, cursor = await full(desk.adapter(), creds)
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 20_000)
    for number in range(1, 16):
        desk.tickets[number].update(deleted=True, description_text="x" * 1_500)
    _, removed, _, _ = await delta(desk.adapter(), creds, cursor)
    assert removed == {f"ticket:{number}" for number in range(1, 16)}
