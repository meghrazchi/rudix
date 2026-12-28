"""Freshdesk access, group members, settings, and the client's error table."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.freshdesk import client as client_module
from app.domains.connectors.providers.freshdesk import tickets as tickets_module
from app.domains.connectors.providers.freshdesk.access import article_access, ticket_access
from app.domains.connectors.providers.freshdesk.config import parse_settings
from app.domains.connectors.providers.freshdesk.normalizer import (
    article_text,
    html_to_text,
    ticket_text,
    timestamp,
)
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_freshdesk_support import (
    FakeFreshdesk,
    agent,
    call,
    credential,
    folder,
)


@pytest.mark.parametrize(
    ("visibility", "open_above", "mode"),
    [
        (1, True, ItemAccessMode.public_in_source),
        (1, False, ItemAccessMode.restricted),
        (2, True, ItemAccessMode.restricted),
        (3, True, ItemAccessMode.restricted),
        (4, True, ItemAccessMode.restricted),
        (7, True, ItemAccessMode.restricted),
        (8, True, ItemAccessMode.unknown),
        (None, True, ItemAccessMode.unknown),
        (True, True, ItemAccessMode.unknown),
        ([1], True, ItemAccessMode.unknown),
    ],
)
def test_article_access(visibility: object, open_above: bool, mode: ItemAccessMode) -> None:
    assert article_access(visibility, open_above=open_above).mode is mode


def test_ticket_without_group_field_is_unknown() -> None:
    assert ticket_access({"id": 1}, None) == ItemAccess.unknown()


@pytest.mark.parametrize(
    "broken",
    [
        "article_without_folder",
        "folder_gone",
        "folder_loop",
        "no_category",
        "category_gone",
    ],
)
async def test_unreadable_folder_chain_closes_the_download(broken: str) -> None:
    desk = FakeFreshdesk()
    if broken == "article_without_folder":
        desk.articles[1]["folder_id"] = None
    elif broken == "folder_gone":
        del desk.folders[20]
    elif broken == "folder_loop":
        desk.folders[20]["parent_folder_id"] = 20
    elif broken == "no_category":
        desk.folders[20]["category_id"] = None
    else:
        desk.categories = []
    found = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )
    assert found is not None and found.access == ItemAccess.unknown()  # type: ignore[attr-defined]


async def test_download_checks_every_parent_folder() -> None:
    desk = FakeFreshdesk()
    desk.folders[20]["parent_folder_id"] = 23
    desk.folders[23] = folder(23, 2)
    found = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )
    assert found.access.mode is ItemAccessMode.restricted  # type: ignore[union-attr]


async def members(desk: FakeFreshdesk, *groups: str) -> dict[str, list[tuple[str, str | None]]]:
    found = await desk.adapter().fetch_group_members(
        group_ids=groups, decrypted_credential=credential()
    )
    return {g.group_id: [(m.provider_id, m.email) for m in g.members] for g in found}


def ids(rows: list[tuple[str, str | None]]) -> list[str]:
    return [row[0] for row in rows]


async def test_group_members_follow_the_ticket_scope() -> None:
    desk = FakeFreshdesk()
    desk.agents[4] = agent(4, 1, type="collaborator")
    desk.agents[5] = agent(5, 2, contact={"active": False, "email": "a5@acme.example.test"})
    desk.agents[6] = agent(6, 2, contact=None)
    desk.groups[50]["agent_ids"] = [2, 3, 5]
    found = await members(desk, "agents", "tickets:50", "tickets:none", "tickets:x", "other")

    assert ids(found["agents"]) == ["1", "2", "3", "5", "6"]
    assert ids(found["tickets:50"]) == ["1", "2", "5"]
    assert ids(found["tickets:none"]) == ["1"]
    assert dict(found["agents"])["5"] is None and dict(found["agents"])["6"] is None
    assert dict(found["agents"])["1"] == "a1@acme.example.test"
    assert set(found) == {"agents", "tickets:50", "tickets:none"}


async def test_removed_member_and_deleted_group() -> None:
    desk = FakeFreshdesk()
    desk.groups[50]["agent_ids"] = []
    found = await members(desk, "tickets:50", "tickets:51")
    assert ids(found["tickets:50"]) == ["1"]
    assert found["tickets:51"] == []


async def test_groups_that_cannot_be_read_are_left_out() -> None:
    desk = FakeFreshdesk()
    desk.groups[51] = {"id": 51}
    desk.fail["/groups/50"] = httpx.Response(403)
    assert set(await members(desk, "tickets:50", "tickets:51", "agents")) == {"agents"}
    desk.fail["/agents"] = httpx.Response(403)
    assert await members(desk, "agents") == {}
    assert await members(desk) == {}


@pytest.mark.parametrize("collaborator", [False, True])
async def test_responder_who_is_no_readable_agent_gets_nothing(collaborator: bool) -> None:
    desk = FakeFreshdesk()
    del desk.agents[3]
    if collaborator:
        desk.agents[3] = agent(3, 1, type="collaborator")
    found = await desk.adapter().download_file_content(
        provider_item_id="ticket:11",
        mime_type=None,
        decrypted_credential=credential(include_tickets=True),
    )
    readers = found.access.readers  # type: ignore[union-attr]
    assert [r.provider_id for r in readers] == ["tickets:50"]


async def test_key_of_an_agent_who_is_no_administrator() -> None:
    desk = FakeFreshdesk()
    desk.fail["/agents"] = httpx.Response(403)
    with pytest.raises(ConnectorPermissionError, match="administrator"):
        await desk.adapter().list_items(**call())


async def test_tickets_need_global_access() -> None:
    desk = FakeFreshdesk()
    desk.me = 2
    await desk.adapter().list_items(**call())
    with pytest.raises(ConnectorPermissionError, match="global ticket access"):
        await desk.adapter().delta_sync(
            **call(decrypted_credential=credential(include_tickets=True))
        )


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401), ConnectorAuthError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(429, headers={"retry-after": "34"}), ConnectorRateLimitError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), None),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[]), ConnectorProviderUnavailableError),
        (httpx.ConnectError("x"), ConnectorProviderUnavailableError),
    ],
)
async def test_error_table(answer: Any, error: type[Exception] | None) -> None:
    desk = FakeFreshdesk()
    desk.fail["/agents/me"] = answer
    with pytest.raises(error or ConnectorProviderUnavailableError) as caught:
        await desk.adapter().list_items(**call())
    assert "placeholder" not in str(caught.value)
    assert all(request.url.host == "acme.freshdesk.com" for request in desk.requests)


@pytest.mark.parametrize("body", [{}, [1], [{"name": "no id"}]])
async def test_a_broken_list_is_an_error(body: Any) -> None:
    desk = FakeFreshdesk()
    desk.fail["/solutions/categories"] = httpx.Response(200, json=body)
    with pytest.raises(ConnectorProviderUnavailableError):
        await desk.adapter().list_items(**call())


async def test_size_and_page_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    desk = FakeFreshdesk()
    monkeypatch.setattr(client_module, "MAX_LIST_PAGES", 1)
    monkeypatch.setattr(client_module, "PAGE_SIZE", 1)
    with pytest.raises(ConnectorProviderUnavailableError, match="too many pages"):
        await members(desk, "agents")
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 2)
    with pytest.raises(ConnectorContentError, match="too large"):
        await desk.adapter().list_items(**call())


async def test_ticket_paging_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    async with client_module.freshdesk_client(
        parse_settings(credential()).account,
        httpx.MockTransport(
            lambda request: httpx.Response(200, json=[], headers={"link": '<x:y>; rel="next"'})
        ),
    ) as client:
        rows, following = await tickets_module.ticket_page(client, "2026-01-01T00:00:00Z", 1, 5)
        assert rows == [] and following == ("2026-01-01T00:00:00Z", 2)
        monkeypatch.setattr(tickets_module, "MAX_PAGES_PER_SECOND", 1)
        with pytest.raises(ConnectorProviderUnavailableError, match="at once"):
            await tickets_module.ticket_page(client, "2026-01-01T00:00:00Z", 1, 5)


async def test_conversations_stop_at_the_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(tickets_module, "MAX_CONVERSATION_PAGES", 2)
    monkeypatch.setattr(tickets_module, "PAGE_SIZE", 1)
    desk = FakeFreshdesk()
    found = await desk.adapter().download_file_content(
        provider_item_id="ticket:11",
        mime_type=None,
        decrypted_credential=credential(include_tickets=True, include_private_notes=True),
    )
    assert found is not None
    text = found[0].decode()
    assert "Refund them" in text and "Sent" not in text


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"service_account_json": None}, ConnectorAuthError),
        ({"service_account_json": {"subdomain": "acme"}}, ConnectorAuthError),
        (
            {"service_account_json": {"subdomain": "evil.test/x", "api_key": "placeholder-key"}},
            ConnectorPermissionError,
        ),
        (
            {"service_account_json": {"subdomain": "a@b", "api_key": "placeholder-key"}},
            ConnectorPermissionError,
        ),
        ({"history_months": 0}, ConnectorPermissionError),
        ({"history_months": "12"}, ConnectorPermissionError),
        ({"include_tickets": "yes"}, ConnectorPermissionError),
    ],
)
def test_bad_credential_and_settings(change: dict, error: type[Exception]) -> None:
    with pytest.raises(error):
        parse_settings({**credential(), **change})


def test_the_key_is_not_in_the_representation() -> None:
    assert "placeholder" not in repr(parse_settings(credential()))


def test_text_helpers() -> None:
    html = "<p><span>a</span></p><script>bad()</script><table><tr><td>b</td><th>c</th></tr></table></style>"
    assert html_to_text(html) == "a\n\nb c"
    assert timestamp("nonsense").year == 1970
    assert timestamp("2026-01-01T00:00:00").tzinfo is not None
    assert "plain" in article_text({"id": 1, "title": "", "description_text": "plain"})
    assert article_text({"id": 1}).startswith("Article 1")
    assert "[truncated]" in article_text({"id": 1, "description": "x" * 1_000_001})
    settings = parse_settings(credential())
    text = ticket_text({"id": 7, "status": 9, "priority": None}, [{"private": None}], settings)
    assert text.startswith("Ticket 7") and "Status: Other" in text and "Priority" not in text
    assert "Status" not in ticket_text({"id": 7}, [], settings)
