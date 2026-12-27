"""Freshservice connector: full pass, changes, downloads, and what is gone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.domains.connectors.providers.freshservice import adapter as adapter_module
from app.domains.connectors.providers.freshservice import articles as articles_module
from app.domains.connectors.providers.freshservice import client as client_module
from app.domains.connectors.providers.freshservice import directory as directory_module
from app.domains.connectors.providers.freshservice import tickets as tickets_module
from app.domains.connectors.providers.freshservice.client import FreshserviceClient
from app.domains.connectors.providers.freshservice.registration import REGISTRATION
from app.domains.connectors.providers.freshservice.tickets import iso
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
    MissingItem,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_freshservice_support import (
    CONNECTION,
    ORG,
    TICKETS,
    FakeFreshservice,
    agent,
    article,
    credential,
    delta,
    folder,
    full,
    ticket,
    workspace,
)


def recent(days: int = 1) -> str:
    return iso(datetime.now(UTC) - timedelta(days=days))


def denied(code: str) -> httpx.Response:
    return httpx.Response(403, json={"code": code, "message": "no"})


@pytest.fixture
def desk() -> FakeFreshservice:
    fake = FakeFreshservice()
    fake.tickets = {11: ticket(11, updated=recent(3))}
    return fake


def test_registration_and_plugin_are_found() -> None:
    assert default_provider_registry.require("freshservice") is not None
    adapter = default_sync_adapter_registry.get("freshservice")
    assert adapter is not None
    assert setup_problems(REGISTRATION, adapter) == []
    assert shared_state("freshservice") == []
    properties = REGISTRATION.config_schema["properties"]
    assert properties["include_tickets"]["default"] is False
    assert properties["include_private_notes"]["default"] is False


async def test_contract_suite(desk: FakeFreshservice) -> None:
    await run_adapter_contract_suite(
        desk.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


async def test_sources_are_the_active_workspaces(desk: FakeFreshservice) -> None:
    desk.workspaces.append(workspace(4, state="inactive"))

    page = await desk.adapter().discover_sources(decrypted_credential=credential())
    assert [(s.provider_source_id, s.name) for s in page.sources] == [
        ("2", "Space 2"),
        ("3", "Space 3"),
    ]
    page = await desk.adapter().discover_sources(decrypted_credential=credential(), query="e 3")
    assert [s.provider_source_id for s in page.sources] == ["3"]


@pytest.mark.parametrize("answer", [denied("require_feature"), httpx.Response(404)])
async def test_an_account_without_workspaces(
    desk: FakeFreshservice, answer: httpx.Response
) -> None:
    desk.fail["/workspaces"] = answer

    page = await desk.adapter().discover_sources(decrypted_credential=credential())
    items, _ = await full(desk.adapter(), credential(workspaces=["0"]))

    assert [s.provider_source_id for s in page.sources] == ["0"]
    assert set(items) == {"article:1", "article:2"}
    assert items["article:2"].access.readers[0].provider_id == "agents:0"


async def test_sign_in_problems_are_said(desk: FakeFreshservice) -> None:
    desk.fail["/agents"] = denied("access_denied")
    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await desk.adapter().discover_sources(decrypted_credential=credential())
    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await full(desk.adapter(), credential())

    desk.fail.clear()
    desk.workspaces = [workspace(2, type="client")]
    with pytest.raises(ConnectorPermissionError, match="MSPs"):
        await desk.adapter().discover_sources(decrypted_credential=credential())


@pytest.mark.parametrize(
    ("changes", "error"),
    [
        ({"service_account_json": None}, ConnectorAuthError),
        ({"service_account_json": {"api_key": "placeholder-key"}}, ConnectorPermissionError),
        (
            {"service_account_json": {"subdomain": "a.evil.test/", "api_key": "placeholder-key"}},
            ConnectorPermissionError,
        ),
        ({"workspaces": []}, ConnectorPermissionError),
        ({"workspaces": ["2", "3"]}, ConnectorPermissionError),
        ({"workspaces": ["x"]}, ConnectorPermissionError),
        ({"history_months": 0}, ConnectorPermissionError),
        ({"include_tickets": "yes"}, ConnectorPermissionError),
    ],
)
async def test_bad_settings_send_nothing(
    desk: FakeFreshservice, changes: dict, error: type[Exception]
) -> None:
    with pytest.raises(error):
        await full(desk.adapter(), credential(**changes))
    assert desk.requests == []


async def test_only_one_source(desk: FakeFreshservice) -> None:
    arguments = {"items": [], "decrypted_credential": credential()}
    assert await desk.adapter().find_gone(provider_source_id="2", **arguments) == set()
    with pytest.raises(ConnectorPermissionError, match="one workspace"):
        await desk.adapter().find_gone(provider_source_id="3", **arguments)


@pytest.mark.parametrize("rows", [[workspace(3)], [workspace(2, state="inactive")], []])
async def test_a_lost_workspace_ends_the_run(desk: FakeFreshservice, rows: list) -> None:
    _, cursor = await full(desk.adapter(), credential())
    desk.workspaces = rows

    with pytest.raises(ConnectorPermissionError, match="not there"):
        await delta(desk.adapter(), credential(), cursor)


async def test_published_articles_only(desk: FakeFreshservice) -> None:
    desk.articles.update(
        {
            4: article(4, approval_status=0),
            5: article(5, approval_status=1),
            6: article(6, deleted=True),
            7: article(7, workspace_id=3),
            8: article(8, status=5),
            9: article(9, url="https://kb.example.test/a", description=""),
        }
    )

    items, cursor = await full(desk.adapter(), credential(), page_size=2)

    assert set(items) == {"article:1", "article:2", "article:5", "article:9"}
    assert items["article:1"].source_url == (
        "https://acme.freshservice.com/support/solutions/articles/1"
    )
    assert cursor["phase"] == "done" and cursor["known"] == [1, 2, 5, 9]
    download = await desk.adapter().download_file_content(
        provider_item_id="article:9", mime_type=None, decrypted_credential=credential()
    )
    assert download is not None and b"https://kb.example.test/a" in download[0]


async def test_delta_reports_changes_and_removals(desk: FakeFreshservice) -> None:
    adapter = desk.adapter()
    items, cursor = await full(adapter, credential())
    same, removed, cursor, _ = await delta(adapter, credential(), cursor)
    assert removed == set()
    assert {k: v.content_hash for k, v in same.items()} == {
        k: v.content_hash for k, v in items.items()
    }

    desk.articles[1] = article(1, description="<p>New</p>")
    del desk.articles[2]
    changed, removed, cursor, full_needed = await delta(adapter, credential(), cursor)

    assert changed["article:1"].content_hash != items["article:1"].content_hash
    assert removed == {"article:2"} and not full_needed
    assert cursor["phase"] == "done" and cursor["known"] == [1]


async def test_a_listing_that_suddenly_loses_much_removes_nothing(
    desk: FakeFreshservice,
) -> None:
    desk.articles = {n: article(n) for n in range(1, 41)}
    _, cursor = await full(desk.adapter(), credential())
    desk.categories = []

    changed, removed, _, full_needed = await delta(desk.adapter(), credential(), cursor)

    assert full_needed and removed == set() and changed == {}


async def test_articles_switched_off_keep_what_was_known(desk: FakeFreshservice) -> None:
    _, cursor = await full(desk.adapter(), credential())
    settings = credential(include_articles=False)

    changed, removed, cursor, _ = await delta(desk.adapter(), settings, cursor)
    assert changed == {} and removed == set() and cursor["known"] == [1, 2]
    items, _ = await full(desk.adapter(), settings)
    assert items == {}


async def test_tickets_hold_no_private_notes_by_default(desk: FakeFreshservice) -> None:
    desk.tickets.update(
        {
            12: ticket(12, updated=recent(2), status=2),
            13: ticket(13, updated=recent(2), spam=True),
            14: ticket(14, updated=recent(2), workspace_id=3),
            15: ticket(15, updated=recent(400)),
        }
    )
    items, _ = await full(desk.adapter(), credential(**TICKETS))
    assert {k for k in items if k.startswith("ticket")} == {"ticket:11"}

    async def text(**extra: object) -> str:
        download = await desk.adapter().download_file_content(
            provider_item_id="ticket:11",
            mime_type=None,
            decrypted_credential=credential(**TICKETS, **extra),
        )
        assert isinstance(download, Download)
        return download[0].decode()

    plain = await text()
    assert "Still broken" in plain and "Priority: Medium" in plain
    assert "Refund them" not in plain and "Passed on" not in plain
    assert items["ticket:11"].content_hash == hash_text(plain)
    everything = await text(include_private_notes=True)
    assert "Refund them" in everything and "[private note]" in everything

    items, _ = await full(desk.adapter(), credential(**TICKETS, include_unsolved_tickets=True))
    assert "ticket:12" in items


async def test_ticket_changes_and_removals(desk: FakeFreshservice) -> None:
    desk.tickets = {n: ticket(n, updated=recent(2)) for n in range(11, 16)}
    adapter = desk.adapter()
    creds = credential(**TICKETS)
    _, cursor = await full(adapter, creds, page_size=2)
    assert cursor["tickets"] == [11, 12, 13, 14, 15]

    soon = iso(datetime.now(UTC) + timedelta(minutes=1))
    desk.tickets[11] = ticket(11, updated=soon, subject="Changed")
    desk.tickets[12] = ticket(12, updated=soon, status=2)
    desk.tickets[13] = ticket(13, updated=soon, deleted=True)
    desk.tickets[14] = ticket(14, updated=soon, spam=True)
    changed, removed, cursor, _ = await delta(adapter, creds, cursor, page_size=2)

    assert changed["ticket:11"].title == "Changed"
    assert removed == {"ticket:12", "ticket:13", "ticket:14"}
    assert cursor["tickets"] == [11, 15]


async def test_very_many_removed_tickets_need_a_full_pass(desk: FakeFreshservice) -> None:
    desk.tickets = {n: ticket(n, updated=recent(2)) for n in range(100, 130)}
    creds = credential(**TICKETS)
    _, cursor = await full(desk.adapter(), creds)
    soon = iso(datetime.now(UTC) + timedelta(minutes=1))
    desk.tickets = {n: ticket(n, updated=soon, deleted=True) for n in range(100, 130)}

    _, removed, _, full_needed = await delta(desk.adapter(), creds, cursor)

    assert full_needed and removed == set()


async def test_a_ticket_deleted_while_listed_is_left_out(desk: FakeFreshservice) -> None:
    desk.fail["/tickets/11/conversations"] = httpx.Response(404)
    creds = credential(**TICKETS)

    items, _ = await full(desk.adapter(), creds)
    assert "ticket:11" not in items
    assert (
        await desk.adapter().download_file_content(
            provider_item_id="ticket:11", mime_type=None, decrypted_credential=creds
        )
        is None
    )


async def test_a_conversation_that_is_too_long_is_marked(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tickets_module, "PAGE_SIZE", 1)
    monkeypatch.setattr(tickets_module, "MAX_CONVERSATION_PAGES", 1)
    creds = credential(**TICKETS)
    download = await desk.adapter().download_file_content(
        provider_item_id="ticket:11", mime_type=None, decrypted_credential=creds
    )
    assert download is not None and b"could not be read" in download[0]

    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 400)
    monkeypatch.setattr(tickets_module, "PAGE_SIZE", 100)
    desk.conversations[11] = [{"id": 1, "body_text": "x" * 500, "private": False}]
    download = await desk.adapter().download_file_content(
        provider_item_id="ticket:11", mime_type=None, decrypted_credential=creds
    )
    assert download is not None and b"could not be read" in download[0]


@pytest.mark.parametrize(
    "item_id", ["folder:1", "article:x", "article:3", "ticket:12", "ticket:11"]
)
async def test_nothing_to_download(desk: FakeFreshservice, item_id: str) -> None:
    desk.tickets[12] = ticket(12, status=2)
    # ticket:11 with tickets switched off
    creds = credential(**TICKETS) if item_id == "ticket:12" else credential()
    assert (
        await desk.adapter().download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=creds
        )
        is None
    )


async def test_a_vanished_item_is_skipped(desk: FakeFreshservice) -> None:
    with pytest.raises(ConnectorContentError):
        await desk.adapter().download_file_content(
            provider_item_id="article:99", mime_type=None, decrypted_credential=credential()
        )


async def test_find_gone(desk: FakeFreshservice) -> None:
    desk.articles[4] = article(4)
    desk.tickets = {
        11: ticket(11, updated=recent()),
        12: ticket(12, updated=recent(400)),
        13: ticket(13, updated=recent(), status=2),
    }
    desk.fail["/solutions/articles/4"] = denied("folder_access_denied")
    desk.fail["/solutions/articles/5"] = denied("access_denied")
    names = [f"article:{n}" for n in (1, 3, 4, 5, 9)] + ["ticket:11", "ticket:12", "ticket:13"]

    gone = await desk.adapter().find_gone(
        items=[MissingItem(name, {}) for name in [*names, "folder:1"]],
        provider_source_id=None,
        decrypted_credential=credential(**TICKETS),
    )

    assert gone == {
        "article:3",
        "article:4",
        "article:9",
        "ticket:12",
        "ticket:13",
        "folder:1",
    }


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (denied("access_denied"), ConnectorPermissionError),
        (httpx.Response(403, content=b"no json"), ConnectorPermissionError),
        (httpx.Response(403, json=["no"]), ConnectorPermissionError),
        (httpx.Response(403, json={"errors": [{"code": "x"}]}), ConnectorPermissionError),
        (httpx.Response(429, headers={"retry-after": "30"}), ConnectorRateLimitError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (httpx.Response(302, headers={"location": "https://evil.example.test/"}), Exception),
        (httpx.ConnectError("down"), ConnectorProviderUnavailableError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={"categories": [{}]}), ConnectorProviderUnavailableError),
        (httpx.Response(404), ConnectorContentError),
    ],
)
async def test_failures_end_the_run(
    desk: FakeFreshservice, answer: httpx.Response | Exception, error: type[Exception]
) -> None:
    desk.fail["/solutions/categories"] = answer

    with pytest.raises(error):
        await full(desk.adapter(), credential())
    assert all(request.url.host == "acme.freshservice.com" for request in desk.requests)


async def test_a_record_that_is_none_is_an_error(desk: FakeFreshservice) -> None:
    desk.fail["/solutions/articles/1"] = httpx.Response(200, json={"article": []})
    with pytest.raises(ConnectorProviderUnavailableError):
        await desk.adapter().download_file_content(
            provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
        )


async def test_oversized_answers_are_not_read(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 10)
    with pytest.raises(ConnectorContentError, match="too large"):
        await full(desk.adapter(), credential())


async def test_lists_that_do_not_end(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    creds = credential()
    endless = httpx.Response(
        200, json={"articles": [article(1)]}, headers={"link": '<https://x>; rel="next"'}
    )
    desk.fail["/solutions/articles"] = endless
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await full(desk.adapter(), creds, page_size=1)

    desk.fail = {
        "/tickets": httpx.Response(
            200,
            json={"tickets": [ticket(11, updated=recent())]},
            headers={"link": '<https://x>; rel="next"'},
        )
    }
    with pytest.raises(ConnectorProviderUnavailableError, match="ticket list"):
        await full(desk.adapter(), credential(**TICKETS), page_size=1)

    desk.fail = {
        "/solutions/folders/20/sub-folders": httpx.Response(
            200, json={"sub_folders": []}, headers={"link": '<https://x>; rel="next"'}
        )
    }
    with pytest.raises(ConnectorProviderUnavailableError, match="unexpectedly long"):
        await full(desk.adapter(), creds)


@pytest.mark.parametrize(
    ("module", "name", "path"),
    [
        (directory_module, "MAX_PAGES", "/workspaces"),
        (articles_module, "MAX_FOLDERS", "/solutions/folders"),
        (adapter_module, "MAX_IDS", "/solutions/articles"),
    ],
)
async def test_more_than_supported_is_an_error(
    desk: FakeFreshservice,
    monkeypatch: pytest.MonkeyPatch,
    module: object,
    name: str,
    path: str,
) -> None:
    monkeypatch.setattr(module, name, 1)
    if name == "MAX_PAGES":
        original = FreshserviceClient.page

        async def one_by_one(self, path, key, page, size=1, params=None):  # type: ignore[no-untyped-def]
            return await original(self, path, key, page, 1, params)

        monkeypatch.setattr(FreshserviceClient, "page", one_by_one)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(desk.adapter(), credential())


async def test_many_workspaces_are_paged(
    desk: FakeFreshservice, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk.workspaces = [workspace(n) for n in range(2, 150)]
    page = await desk.adapter().discover_sources(decrypted_credential=credential())
    assert len(page.sources) == 148

    original = desk.route

    def gone_on_page_two(path: str, query: dict[str, str]) -> httpx.Response:
        if query.get("page") == "2":
            return httpx.Response(404)
        return original(path, query)

    monkeypatch.setattr(desk, "route", gone_on_page_two)
    with pytest.raises(ConnectorContentError):
        await desk.adapter().discover_sources(decrypted_credential=credential())


async def test_categories_and_folders_of_several_pages(desk: FakeFreshservice) -> None:
    desk.categories.extend({"id": n, "workspace_id": 2} for n in (11, 12))
    desk.folders.update({22: folder(22), 23: folder(23, category_id=11)})
    desk.articles[5] = article(5, folder=23)

    items, _ = await full(desk.adapter(), credential(), page_size=1)

    assert set(items) == {"article:1", "article:2", "article:5"}


async def test_nothing_is_listed_twice_after_done(desk: FakeFreshservice) -> None:
    page = await desk.adapter().list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(),
        cursor={"phase": "done"},
        page_size=10,
    )
    assert page.items == [] and not page.has_more
    assert await desk.adapter().fetch_group_members(group_ids=[], decrypted_credential={}) == []


async def test_two_connections_share_no_memory(desk: FakeFreshservice) -> None:
    desk.agents = {2: agent(2)}
    adapter = desk.adapter()
    creds = credential(**TICKETS)
    await full(adapter, creds)
    before = len(desk.requests)
    await full(adapter, {**creds, "connection_scope": "another"})
    people = [r for r in desk.requests[before:] if r.url.path.endswith("/agents/2")]
    assert len(people) == 1


async def test_markup_becomes_plain_text(desk: FakeFreshservice) -> None:
    html = (
        "<h2>Head</h2><script>bad()</script><style>p {}</style></script>"
        "<table><tr><td>one</td><th>two</th></tr></table><p><b>three</b>&nbsp;four<br>five</p></p>"
    )
    desk.articles = {1: article(1, description=html)}

    download = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )

    assert download is not None
    text = download[0].decode()
    assert "bad()" not in text and "p {}" not in text
    assert "one two" in text and "three four" in text and "five" in text


async def test_tickets_of_an_account_without_workspaces(desk: FakeFreshservice) -> None:
    desk.workspaces = []
    desk.tickets = {n: ticket(n, updated=recent(2)) for n in range(11, 14)}
    creds = credential(**TICKETS, workspaces=["0"])

    items, cursor = await full(desk.adapter(), creds, page_size=1)
    changed, removed, _, _ = await delta(
        desk.adapter(),
        creds,
        {**cursor, "started_at": recent(5)},
        page_size=1,
    )

    assert {"ticket:11", "ticket:12", "ticket:13"} <= set(items) & set(changed)
    assert removed == set()
    lists = [r for r in desk.requests if r.url.path.endswith("/tickets")]
    assert all("workspace_id" not in r.url.params for r in lists)


async def test_a_deleted_folder_in_a_list_is_left_out(desk: FakeFreshservice) -> None:
    desk.folders[21] = folder(21, deleted=True)
    items, _ = await full(desk.adapter(), credential())
    assert set(items) == {"article:1"}


async def test_a_ticket_moved_or_deleted_is_gone(desk: FakeFreshservice) -> None:
    desk.tickets = {
        11: ticket(11, updated=recent(), workspace_id=3),
        12: ticket(12, updated=recent(), deleted=True),
    }
    gone = await desk.adapter().find_gone(
        items=[MissingItem("ticket:11", {}), MissingItem("ticket:12", {})],
        provider_source_id=None,
        decrypted_credential=credential(**TICKETS),
    )
    assert gone == {"ticket:11", "ticket:12"}
