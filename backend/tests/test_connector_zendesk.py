"""Zendesk connector: full pass, delta, deletions, and downloads against a handwritten help desk."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.zendesk import plugin
from app.domains.connectors.providers.zendesk.adapter import ZendeskConnectorAdapter
from app.domains.connectors.providers.zendesk.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import setup_fields
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_zendesk_support import FakeZendesk, article, credential, ticket

ORG = str(uuid4())
CONNECTION = str(uuid4())


def _call(**extra: Any) -> dict[str, Any]:
    return {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "page_size": 100,
        **extra,
    }


async def full(
    adapter: ZendeskConnectorAdapter, cred: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    cursor: dict[str, Any] = {}
    items: dict[str, Any] = {}
    for _ in range(100):
        page = await adapter.list_items(**_call(decrypted_credential=cred, cursor=cursor))
        items.update({item.provider_item_id: item for item in page.items})
        if not page.has_more:
            assert page.next_cursor is None
            return items, cursor
        assert page.next_cursor is not None
        cursor = page.next_cursor
    raise AssertionError("endless full pass")


async def delta(
    adapter: ZendeskConnectorAdapter, cred: dict[str, Any], cursor: dict[str, Any]
) -> tuple[dict[str, Any], set[str], dict[str, Any]]:
    changed: dict[str, Any] = {}
    deleted: set[str] = set()
    for _ in range(100):
        page = await adapter.delta_sync(**_call(decrypted_credential=cred, cursor=cursor))
        for entry in page.items:
            if entry.is_deleted:
                deleted.add(entry.provider_item_id)
            else:
                changed[entry.provider_item_id] = entry.item
        assert page.next_cursor is not None
        cursor = page.next_cursor
        if not page.has_more:
            return changed, deleted, cursor
    raise AssertionError("endless delta")


@pytest.fixture
def desk() -> FakeZendesk:
    fake = FakeZendesk()
    fake.articles = [
        article(1),
        article(2, user_segment_id=7),
        article(3, draft=True),
    ]
    fake.tickets = [ticket(11), ticket(12, group_id=None, assignee_id=None), ticket(13)]
    fake.tickets.append(ticket(14, status="open"))
    return fake


def test_registration_and_plugin() -> None:
    assert plugin.PROVIDER_KEY == REGISTRATION.key == "zendesk"
    assert isinstance(plugin.ADAPTER, ZendeskConnectorAdapter)
    assert default_provider_registry.require("zendesk") == REGISTRATION
    assert default_sync_adapter_registry.require("zendesk") is plugin.ADAPTER
    oauth = REGISTRATION.oauth
    assert oauth is not None
    assert oauth.default_scopes == ("read",)
    assert oauth.exchange_sends == ("scope",)
    assert oauth.revoke_style == "bearer_delete"
    assert REGISTRATION.reports_access and REGISTRATION.source_field is None
    assert [f.name for f in setup_fields(REGISTRATION) if f.step != "advanced"] == ["subdomain"]
    assert setup_problems(REGISTRATION, plugin.ADAPTER) == []
    assert shared_state(plugin.ADAPTER) == []
    assert (
        oauth.resolve_endpoint(oauth.token_endpoint, {"subdomain": "acme"})
        == "https://acme.zendesk.com/oauth/tokens"
    )
    for bad in ("evil.com/", "a.b", "-a", "", "A"):
        with pytest.raises(ValueError, match="subdomain"):
            oauth.resolve_endpoint(oauth.token_endpoint, {"subdomain": bad})


async def test_contract_suite(desk: FakeZendesk) -> None:
    await run_adapter_contract_suite(
        desk.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


async def test_full_pass_then_repeat_gives_the_same_hashes(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    items, cursor = await full(adapter, credential())

    assert set(items) == {"article:1", "article:2", "ticket:11", "ticket:12", "ticket:13"}
    assert items["article:1"].access.mode is ItemAccessMode.public_in_source
    assert [r.provider_id for r in items["article:2"].access.readers] == ["segment:7"]
    assert items["article:1"].item_type == "wiki_page"
    assert items["article:1"].source_url == "https://help.example.com/a/1"
    assert items["ticket:11"].item_type == "issue"
    assert items["ticket:11"].source_url == "https://acme.zendesk.com/agent/tickets/11"
    assert items["ticket:11"].visibility == "restricted"
    assert cursor["phase"] == "done"
    assert cursor["known"] == [1, 2]
    # One request per 30 days of history, the last one open ended.
    assert len(desk.queries) == 2
    assert "updated<" in desk.queries[0] and "updated<" not in desk.queries[1]
    assert "status:solved status:closed" in desk.queries[0]

    again, _ = await full(adapter, credential())
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in items.items()
    }


async def test_ticket_text_is_the_download(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    items, _ = await full(adapter, credential())

    result = await adapter.download_file_content(
        provider_item_id="ticket:11", mime_type="text/plain", decrypted_credential=credential()
    )
    assert result is not None
    content, filename, mime = result
    text = content.decode()
    assert (filename, mime) == ("Ticket 11_ printer.txt", "text/plain")
    assert "Status: solved" in text and "Tags: a, b" in text
    assert "Pat Customer (2026-12-01 10:00 UTC):\nIt is broken" in text
    assert "secret note" not in text
    assert "pat@example.com" not in text
    from app.domains.connectors.sdk.content_hash import hash_text

    assert hash_text(text) == items["ticket:11"].content_hash


async def test_internal_notes_are_opt_in(desk: FakeZendesk) -> None:
    result = await desk.adapter().download_file_content(
        provider_item_id="ticket:11",
        mime_type=None,
        decrypted_credential=credential(include_internal_notes=True),
    )
    assert result is not None
    assert "Ann Agent [internal note] (2026-12-01 11:00 UTC):\nsecret note" in result[0].decode()


async def test_article_download(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    result = await adapter.download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )
    assert result is not None
    assert result[0] == b"Article 1\n\nHello world\n"


async def test_download_refuses_what_is_not_synced(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    for item_id in ("folder:1", "ticket:x", "article:3", "ticket:14"):
        assert (
            await adapter.download_file_content(
                provider_item_id=item_id, mime_type=None, decrypted_credential=credential()
            )
            is None
        )
    with pytest.raises(ConnectorContentError):
        await adapter.download_file_content(
            provider_item_id="ticket:99", mime_type=None, decrypted_credential=credential()
        )
    desk.gone_comments.add(11)
    assert (
        await adapter.download_file_content(
            provider_item_id="ticket:11", mime_type=None, decrypted_credential=credential()
        )
        is None
    )


async def test_delta_reports_changes_and_removals(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    items, cursor = await full(adapter, credential())
    desk.queries.clear()

    desk.articles = [article(1, body="<p>New text</p>")]  # 2 is archived
    desk.comments[11] = [desk.comment(100, "Redacted")]
    desk.tickets = [ticket(11), ticket(13, status="open"), ticket(12, group_id=5)]
    desk.gone_comments.add(12)
    desk.deleted = [15, 16]

    changed, deleted, after = await delta(adapter, credential(), cursor)

    assert set(changed) == {"article:1", "ticket:11"}
    assert changed["article:1"].content_hash != items["article:1"].content_hash
    assert changed["ticket:11"].content_hash != items["ticket:11"].content_hash
    assert deleted == {"article:2", "ticket:12", "ticket:13", "ticket:15", "ticket:16"}
    assert after["phase"] == "done" and after["known"] == [1]
    since = datetime.fromisoformat(cursor["started_at"]).astimezone(UTC)
    assert desk.queries[0].startswith("updated>")
    assert "status:" not in desk.queries[0]
    assert desk.queries[0][len("updated>") :] < since.strftime("%Y-%m-%dT%H:%M:%SZ")

    # A second run without changes reports the same content and removes no article.
    again, removed, _ = await delta(adapter, credential(), after)
    assert again["article:1"].content_hash == changed["article:1"].content_hash
    assert "article:1" not in removed


async def test_turning_articles_off_removes_them(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    _, cursor = await full(adapter, credential())
    off = credential(include_articles=False, include_tickets=False)

    changed, deleted, after = await delta(adapter, off, cursor)

    assert changed == {} and deleted == {"article:1", "article:2"}
    assert after["known"] == []


async def test_full_pass_with_parts_switched_off(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    items, cursor = await full(adapter, credential(include_articles=False))
    assert all(key.startswith("ticket:") for key in items)
    assert cursor["known"] == []
    items, cursor = await full(adapter, credential(include_tickets=False))
    assert set(items) == {"article:1", "article:2"}
    assert cursor["known"] == [1, 2]
    items, _ = await full(adapter, credential(include_tickets=False, include_articles=False))
    assert items == {}
    done = await adapter.list_items(**_call(decrypted_credential=credential(), cursor=cursor))
    assert done.items == [] and not done.has_more


async def test_several_pages(desk: FakeZendesk) -> None:
    desk.page_size = 1
    adapter = desk.adapter()
    items, cursor = await full(adapter, credential(history_months=1))
    assert len(items) == 5
    desk.deleted = [15, 16]
    changed, deleted, _ = await delta(adapter, credential(), cursor)
    # The open ticket is outside the selection; removing what was never synced does nothing.
    assert set(changed) == set(items)
    assert deleted == {"ticket:14", "ticket:15", "ticket:16"}


async def test_filters(desk: FakeZendesk) -> None:
    desk.tickets = [
        ticket(11, group_id=5, brand_id=9),
        ticket(12, group_id=6, brand_id=9),
        ticket(13, group_id=5, brand_id=8, status="open"),
    ]
    cred = credential(history_months=1, ticket_group_ids=["5"], brand_ids=["9"])
    adapter = desk.adapter()
    items, _ = await full(adapter, cred)
    assert [key for key in items if key.startswith("ticket")] == ["ticket:11"]
    assert desk.queries[0].endswith("status:solved status:closed group:5 brand:9")
    open_too, _ = await full(
        adapter, credential(history_months=1, include_all_ticket_statuses=True)
    )
    assert "ticket:13" in open_too


async def test_expired_search_cursor_restarts_the_window(desk: FakeZendesk) -> None:
    desk.page_size = 1
    desk.expired_cursors = 1
    items, _ = await full(desk.adapter(), credential(history_months=1, include_articles=False))
    assert set(items) == {"ticket:11", "ticket:12", "ticket:13"}


async def test_cursor_that_always_expires_fails(desk: FakeZendesk) -> None:
    desk.page_size = 1
    desk.expired_cursors = 100
    with pytest.raises(ConnectorContentError):
        await full(desk.adapter(), credential(history_months=1))
    desk.expired_cursors = 0
    desk.broken_search = True
    with pytest.raises(ConnectorContentError):
        await full(desk.adapter(), credential(history_months=1))


async def test_an_end_user_account_is_refused(desk: FakeZendesk) -> None:
    desk.me_role = "end-user"
    with pytest.raises(ConnectorPermissionError):
        await full(desk.adapter(), credential())


async def test_refused_comments_fail_the_run(desk: FakeZendesk) -> None:
    desk.forbidden.add("/api/v2/tickets/11/comments")
    with pytest.raises(ConnectorPermissionError):
        await full(desk.adapter(), credential())


async def test_too_many_articles_fail(desk: FakeZendesk, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.domains.connectors.providers.zendesk import adapter as module

    monkeypatch.setattr(module, "MAX_ARTICLES", 1)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(desk.adapter(), credential())


async def test_nothing_leaves_the_customer_host(desk: FakeZendesk) -> None:
    desk.page_size = 1
    _, cursor = await full(desk.adapter(), credential())
    await delta(desk.adapter(), credential(), cursor)
    assert {request.url.host for request in desk.requests} == {"acme.zendesk.com"}
    assert all(request.method == "GET" for request in desk.requests)
    assert isinstance(desk.requests[0], httpx.Request)


async def test_many_missing_articles_ask_for_a_full_pass(desk: FakeZendesk) -> None:
    desk.articles = [article(number) for number in range(1, 41)]
    adapter = desk.adapter()
    _, cursor = await full(adapter, credential())
    desk.articles = []
    page = await adapter.delta_sync(**_call(decrypted_credential=credential(), cursor=cursor))
    assert page.items == [] and page.full_pass_needed and not page.has_more


async def test_a_long_pause_asks_for_a_full_pass(desk: FakeZendesk) -> None:
    adapter = desk.adapter()
    _, cursor = await full(adapter, credential())
    for started, needed in (("2026-01-01T00:00:00+00:00", True), (cursor["started_at"], False)):
        flags, state = [], {**cursor, "started_at": started}
        while True:
            page = await adapter.delta_sync(
                **_call(decrypted_credential=credential(), cursor=state)
            )
            flags.append(page.full_pass_needed)
            assert page.next_cursor is not None
            state = page.next_cursor
            if not page.has_more:
                break
        assert flags[-1] is needed and not any(flags[:-1])


async def test_one_adapter_keeps_nothing_between_connections(desk: FakeZendesk) -> None:
    """Two organizations with the same token each read their own answers, every time."""
    adapter = desk.adapter()
    texts = []
    for scope, body in (("org-a:1", "<p>ours</p>"), ("org-b:2", "<p>theirs</p>")):
        desk.articles = [article(1, body=body)]
        result = await adapter.download_file_content(
            provider_item_id="article:1",
            mime_type=None,
            decrypted_credential=credential(connection_scope=scope),
        )
        assert result is not None
        texts.append(result[0])
    assert texts == [b"Article 1\n\nours\n", b"Article 1\n\ntheirs\n"]
