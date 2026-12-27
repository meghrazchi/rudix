"""Freshdesk connector: full pass, changes, downloads, and what is gone."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.domains.connectors.providers.freshdesk import adapter as adapter_module
from app.domains.connectors.providers.freshdesk import client as client_module
from app.domains.connectors.providers.freshdesk import tickets as tickets_module
from app.domains.connectors.providers.freshdesk.registration import REGISTRATION
from app.domains.connectors.providers.freshdesk.tickets import iso
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    Download,
    MissingItem,
    default_sync_adapter_registry,
)
from app.domains.connectors.services.provider_registry import default_provider_registry
from app.domains.connectors.services.setup_schema import setup_fields
from tests.connector_contract import setup_problems, shared_state
from tests.test_connector_freshdesk_support import (
    CONNECTION,
    ORG,
    FakeFreshdesk,
    article,
    credential,
    delta,
    folder,
    full,
    ticket,
)

TICKETS = {"include_tickets": True}


def recent(days: int = 1) -> str:
    return iso(datetime.now(UTC) - timedelta(days=days))


@pytest.fixture
def desk() -> FakeFreshdesk:
    fake = FakeFreshdesk()
    fake.tickets = {
        11: ticket(11, updated=recent(3)),
        12: ticket(12, updated=recent(2), group_id=None, responder_id=None),
    }
    return fake


def test_registration_and_plugin_are_found() -> None:
    assert default_provider_registry.require("freshdesk") is not None
    assert default_sync_adapter_registry.get("freshdesk") is not None
    assert setup_problems(REGISTRATION, default_sync_adapter_registry.get("freshdesk")) == []
    assert shared_state("freshdesk") == []
    assert [field.name for field in setup_fields(REGISTRATION)]
    properties = REGISTRATION.config_schema["properties"]
    assert properties["include_tickets"]["default"] is False
    assert properties["include_private_notes"]["default"] is False


async def test_contract_suite(desk: FakeFreshdesk) -> None:
    await run_adapter_contract_suite(
        desk.adapter(), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )


async def test_articles_only_by_default(desk: FakeFreshdesk) -> None:
    items, cursor = await full(desk.adapter(), credential())

    assert set(items) == {"article:1", "article:2"}
    assert items["article:1"].access.mode is ItemAccessMode.public_in_source
    assert (
        items["article:1"].source_url == "https://acme.freshdesk.com/support/solutions/articles/1"
    )
    assert [r.provider_id for r in items["article:2"].access.readers] == ["agents"]
    assert items["article:2"].source_url == "https://acme.freshdesk.com/a/solutions/articles/2"
    assert items["article:2"].visibility == "restricted"
    assert cursor == {**cursor, "phase": "done", "known": [1, 2], "tickets": []}
    assert not any("/tickets" in request.url.path for request in desk.requests)


async def test_full_pass_in_small_pages_gives_the_same_items(desk: FakeFreshdesk) -> None:
    desk.folders[22] = folder(22, 1, parent_folder_id=21)
    desk.folders[21]["sub_folders_count"] = 1
    desk.articles[4] = article(4, folder=22)
    large, _ = await full(desk.adapter(), credential(**TICKETS))
    small, _ = await full(desk.adapter(), credential(**TICKETS), page_size=1)

    assert set(large) == {"article:1", "article:2", "article:4", "ticket:11", "ticket:12"}
    assert {k: v.content_hash for k, v in large.items()} == {
        k: v.content_hash for k, v in small.items()
    }
    # Visible to all users itself, but its parent folder is for agents.
    assert large["article:4"].access.mode is ItemAccessMode.restricted
    assert [r.provider_id for r in large["ticket:11"].access.readers] == ["tickets:50", "3"]
    assert [r.provider_id for r in large["ticket:12"].access.readers] == ["tickets:none"]


async def test_category_in_no_portal_is_for_agents(desk: FakeFreshdesk) -> None:
    desk.categories = [{"id": 10, "visible_in_portals": []}]
    items, _ = await full(desk.adapter(), credential())
    assert items["article:1"].access.mode is ItemAccessMode.restricted
    found = await desk.adapter().download_file_content(
        provider_item_id="article:1", mime_type=None, decrypted_credential=credential()
    )
    assert isinstance(found, Download)
    assert found.access.mode is ItemAccessMode.restricted


async def test_ticket_text_holds_no_names_and_no_private_notes(desk: FakeFreshdesk) -> None:
    for notes in (False, True):
        secrets = credential(**TICKETS, include_private_notes=notes)
        found = await desk.adapter().download_file_content(
            provider_item_id="ticket:11", mime_type=None, decrypted_credential=secrets
        )
        assert found is not None
        text = found[0].decode()
        assert "Question 11" in text and "Still broken" in text and "Sent" in text
        assert "Status: Resolved" in text and "Priority: Medium" in text and "Tags: a, b" in text
        assert "Customer (2026-12-20 09:00 UTC)" in text
        assert ("Refund them" in text) is notes
        assert ("[private note]" in text) is notes
        assert "@" not in text


async def test_unsolved_spam_and_deleted_tickets_are_left_out(desk: FakeFreshdesk) -> None:
    desk.tickets[13] = ticket(13, updated=recent(), status=2)
    desk.tickets[14] = ticket(14, updated=recent(), spam=True)
    desk.tickets[15] = ticket(15, updated=recent(), deleted=True)
    desk.tickets[16] = ticket(16, updated=recent(400))
    items, _ = await full(desk.adapter(), credential(**TICKETS, include_articles=False))
    assert set(items) == {"ticket:11", "ticket:12"}

    items, _ = await full(
        desk.adapter(),
        credential(**TICKETS, include_articles=False, include_unsolved_tickets=True),
    )
    assert set(items) == {"ticket:11", "ticket:12", "ticket:13"}


async def test_delta_reports_changes_and_removals(desk: FakeFreshdesk) -> None:
    secrets = credential(**TICKETS)
    adapter = desk.adapter()
    before, cursor = await full(adapter, secrets)
    desk.tickets[13] = ticket(13, updated=recent(2))
    desk.tickets[14] = ticket(14, updated=recent(2))
    _, _, cursor, _ = await delta(adapter, secrets, cursor)
    assert cursor["tickets"] == [11, 12]  # changed before the last run, so not listed
    before, cursor = await full(adapter, secrets)
    assert cursor["tickets"] == [11, 12, 13, 14]

    soon = iso(datetime.now(UTC) + timedelta(seconds=5))
    desk.articles[1]["description"] = "<p>New words</p>"
    del desk.articles[2]
    desk.tickets[11].update(status=2, updated_at=soon)
    desk.tickets[12].update(deleted=True, updated_at=soon)
    desk.tickets[13].update(spam=True, updated_at=soon)
    desk.tickets[14].update(subject="Renamed", updated_at=soon)
    changed, removed, cursor, needed = await delta(adapter, secrets, cursor, page_size=1)

    assert set(changed) == {"article:1", "ticket:14"}
    assert changed["article:1"].content_hash != before["article:1"].content_hash
    assert removed == {"article:2", "ticket:11", "ticket:12", "ticket:13"}
    assert not needed
    assert cursor == {
        "phase": "done",
        "started_at": cursor["started_at"],
        "known": [1],
        "tickets": [14],
    }


async def test_many_missing_articles_ask_for_a_full_pass(desk: FakeFreshdesk) -> None:
    desk.articles = {number: article(number) for number in range(1, 26)}
    adapter = desk.adapter()
    _, cursor = await full(adapter, credential())
    desk.articles = {}
    _, removed, _, needed = await delta(adapter, credential(), cursor)
    assert removed == set() and needed


async def test_many_removed_tickets_ask_for_a_full_pass(desk: FakeFreshdesk) -> None:
    secrets = credential(**TICKETS, include_articles=False)
    desk.tickets = {n: ticket(n, updated=recent()) for n in range(1, 26)}
    adapter = desk.adapter()
    _, cursor = await full(adapter, secrets)
    soon = iso(datetime.now(UTC) + timedelta(seconds=5))
    for row in desk.tickets.values():
        row.update(spam=True, updated_at=soon)
    _, removed, _, needed = await delta(adapter, secrets, cursor)
    assert removed == set() and needed


async def test_an_old_cursor_asks_for_a_full_pass(desk: FakeFreshdesk) -> None:
    adapter = desk.adapter()
    old = {"phase": "done", "started_at": recent(40), "known": [1, 2], "tickets": []}
    _, _, _, needed = await delta(adapter, credential(), old)
    assert needed
    # The first delta ever has nothing to compare with.
    changed, removed, _, needed = await delta(adapter, credential(), {})
    assert set(changed) == {"article:1", "article:2"} and not removed and not needed


async def test_delta_without_articles_keeps_what_was_known(desk: FakeFreshdesk) -> None:
    adapter = desk.adapter()
    old = {"phase": "done", "started_at": recent(), "known": [1, 2], "tickets": []}
    changed, removed, cursor, _ = await delta(adapter, credential(include_articles=False), old)
    assert not changed and not removed
    assert cursor["known"] == [1, 2]


async def test_tickets_of_one_second_are_paged_by_number(desk: FakeFreshdesk) -> None:
    same = recent()
    desk.tickets = {n: ticket(n, updated=same) for n in range(1, 8)}
    items, _ = await full(
        desk.adapter(), credential(**TICKETS, include_articles=False), page_size=2
    )
    assert len(items) == 7


async def test_a_list_that_never_moves_on_fails(desk: FakeFreshdesk) -> None:
    def same_page(path: str, rows: list[dict]) -> None:
        import httpx

        desk.fail[path] = httpx.Response(200, json=rows, headers={"link": '<x:y>; rel="next"'})

    same_page("/tickets", [desk.tickets[11]])
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats a page of tickets"):
        await full(desk.adapter(), credential(**TICKETS, include_articles=False))

    same_page("/solutions/categories", [])
    with pytest.raises(ConnectorProviderUnavailableError, match="repeats a page"):
        await full(desk.adapter(), credential())


async def test_a_ticket_deleted_during_the_pass_is_left_out(desk: FakeFreshdesk) -> None:
    import httpx

    desk.fail["/tickets/11/conversations"] = httpx.Response(404)
    secrets = credential(**TICKETS, include_articles=False)
    items, _ = await full(desk.adapter(), secrets)
    assert set(items) == {"ticket:12"}
    gone = await desk.adapter().download_file_content(
        provider_item_id="ticket:11", mime_type=None, decrypted_credential=secrets
    )
    assert gone is None


async def test_a_folder_deleted_during_the_walk_is_empty(desk: FakeFreshdesk) -> None:
    import httpx

    desk.fail["/solutions/folders/21/articles"] = httpx.Response(404)
    items, _ = await full(desk.adapter(), credential())
    assert set(items) == {"article:1"}
    desk.fail["/solutions/categories"] = httpx.Response(404)
    with pytest.raises(ConnectorContentError):
        await full(desk.adapter(), credential())


@pytest.mark.parametrize("limit", ["MAX_IDS", "MAX_FOLDERS", "MAX_PAGES"])
async def test_limits_fail_instead_of_ending_early(
    desk: FakeFreshdesk, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    from app.domains.connectors.providers.freshdesk import articles

    module = adapter_module if limit == "MAX_IDS" else articles
    monkeypatch.setattr(module, limit, 1)
    desk.articles[4] = article(4)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(desk.adapter(), credential(), page_size=1)


@pytest.mark.parametrize(
    ("item_id", "settings"),
    [
        ("folder:1", {}),
        ("article:x", {}),
        ("ticket:11", {}),
        ("article:1", {"include_articles": False}),
        ("article:3", {}),
        ("ticket:13", TICKETS),
        ("ticket:15", TICKETS),
    ],
)
async def test_nothing_to_download(desk: FakeFreshdesk, item_id: str, settings: dict) -> None:
    desk.tickets[13] = ticket(13, status=2)
    desk.tickets[15] = ticket(15, deleted=True)
    found = await desk.adapter().download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=credential(**settings)
    )
    assert found is None


async def test_download_of_a_deleted_article(desk: FakeFreshdesk) -> None:
    with pytest.raises(ConnectorContentError):
        await desk.adapter().download_file_content(
            provider_item_id="article:99", mime_type=None, decrypted_credential=credential()
        )


async def test_download_is_the_listed_text(desk: FakeFreshdesk) -> None:
    secrets = credential(**TICKETS)
    items, _ = await full(desk.adapter(), secrets)
    from app.domains.connectors.sdk.content_hash import hash_text

    for item_id, item in items.items():
        found = await desk.adapter().download_file_content(
            provider_item_id=item_id, mime_type=item.mime_type, decrypted_credential=secrets
        )
        assert isinstance(found, Download)
        assert hash_text(found[0].decode()) == item.content_hash
        assert found.access == item.access


def missing(*ids: str) -> list[MissingItem]:
    return [MissingItem(value, "wiki_page") for value in ids]


async def test_find_gone_reads_each_item(desk: FakeFreshdesk) -> None:
    import httpx

    desk.tickets[13] = ticket(13, updated=recent(), status=2)
    desk.tickets[14] = ticket(14, updated=recent(400))
    desk.fail["/solutions/articles/2"] = httpx.Response(403)
    gone = await desk.adapter().find_gone(
        items=missing(
            "article:1",
            "article:2",
            "article:3",
            "article:99",
            "ticket:11",
            "ticket:13",
            "ticket:14",
            "article:x",
            "page:1",
        ),
        provider_source_id=None,
        decrypted_credential=credential(**TICKETS),
    )
    assert gone == {"article:3", "article:99", "ticket:13", "ticket:14", "article:x", "page:1"}


async def test_separate_sources_are_refused(desk: FakeFreshdesk) -> None:
    with pytest.raises(ConnectorPermissionError):
        await desk.adapter().find_gone(
            items=missing("article:1"),
            provider_source_id="folder",
            decrypted_credential=credential(),
        )


async def test_many_empty_folders_do_not_end_the_walk(desk: FakeFreshdesk) -> None:
    for number in range(30, 60):
        desk.folders[number] = folder(number)
    desk.folders[60] = folder(60)
    desk.articles = {1: article(1, folder=60)}
    items, _ = await full(desk.adapter(), credential())
    assert set(items) == {"article:1"}


async def test_removed_tickets_over_several_pages(desk: FakeFreshdesk) -> None:
    secrets = credential(**TICKETS, include_articles=False)
    desk.tickets = {n: ticket(n, updated=recent()) for n in range(1, 10)}
    adapter = desk.adapter()
    _, cursor = await full(adapter, secrets)
    for offset, number in enumerate(range(1, 4)):
        soon = iso(datetime.now(UTC) + timedelta(seconds=5 + offset * 5))
        desk.tickets[number].update(deleted=True, updated_at=soon)
    _, removed, cursor, needed = await delta(adapter, secrets, cursor, page_size=1)
    assert removed == {"ticket:1", "ticket:2", "ticket:3"} and not needed
    assert cursor["tickets"] == [4, 5, 6, 7, 8, 9]


@pytest.mark.parametrize("large", [1, 2])
async def test_one_too_large_conversation_page_keeps_the_ticket(
    desk: FakeFreshdesk, monkeypatch: pytest.MonkeyPatch, large: int
) -> None:
    monkeypatch.setattr(tickets_module, "PAGE_SIZE", 1)
    chosen = credential(include_tickets=True, include_private_notes=True)
    whole, cursor = await full(desk.adapter(), chosen)
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 100_000)
    desk.conversations[11][large - 1]["body_text"] = "x" * 100_000
    items, _ = await full(desk.adapter(), chosen)
    assert set(items) == set(whole)
    assert items["ticket:11"].content_hash != whole["ticket:11"].content_hash
    assert items["ticket:12"].content_hash == whole["ticket:12"].content_hash
    desk.tickets[11]["updated_at"] = recent(0)
    changed, removed, _, _ = await delta(desk.adapter(), chosen, cursor)
    assert removed == set()
    assert changed["ticket:11"].content_hash == items["ticket:11"].content_hash
    found = await desk.adapter().download_file_content(
        provider_item_id="ticket:11", mime_type=None, decrypted_credential=chosen
    )
    assert found is not None
    text = found[0].decode()
    assert hash_text(text) == items["ticket:11"].content_hash
    assert "Question 11" in text and "could not be read" in text
    assert ("Still broken" in text) is (large == 2)


async def test_a_too_large_item_is_not_gone(
    desk: FakeFreshdesk, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 2)
    gone = await desk.adapter().find_gone(
        items=missing("ticket:11", "article:1"),
        provider_source_id=None,
        decrypted_credential=credential(include_tickets=True),
    )
    assert gone == set()
