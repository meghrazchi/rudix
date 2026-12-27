"""ServiceNow full pass and delta: paging, changes, deletions, hidden rows, time zones."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers import servicenow
from app.domains.connectors.providers.servicenow import client as client_module
from app.domains.connectors.providers.servicenow import plugin, walker
from app.domains.connectors.providers.servicenow.registration import REGISTRATION
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)
from app.models.enums import ExternalItemType
from tests.connector_contract import shared_state
from tests.test_connector_servicenow_fake import (
    CONNECTION,
    NOW,
    ORG,
    FakeServiceNow,
    adapter_for,
    call_arguments,
    credential,
    delta,
    full,
    sid,
)

LATER = NOW + timedelta(hours=1)
CHANGED = "2026-12-20 12:30:00"


def kb(number: int) -> str:
    return f"kb_knowledge:{sid(number)}"


def inc(number: int) -> str:
    return f"incident:{sid(number)}"


@pytest.fixture
def fake() -> FakeServiceNow:
    server = FakeServiceNow()
    server.criterion(50, user=sid(10))
    server.user(10)
    server.base(1, can=(50,))
    for number in range(101, 106):
        server.article(number)
    for number in range(201, 204):
        server.ticket(number, caller_id=sid(10))
    return server


async def test_contract_and_registration(fake: FakeServiceNow) -> None:
    await run_adapter_contract_suite(
        adapter_for(fake), organization_id=ORG, connection_id=CONNECTION, credential=credential()
    )
    assert servicenow.__doc__
    assert plugin.PROVIDER_KEY == REGISTRATION.key == "servicenow"
    oauth = REGISTRATION.oauth
    assert oauth is not None
    assert oauth.exchange_sends == ("state",)
    url = oauth.resolve_endpoint(oauth.token_endpoint, {"instance": "acme"})
    assert url == "https://acme.service-now.com/oauth_token.do"
    for bad in ("evil.com/", "a.b", "-a", "a-", "", "A"):
        with pytest.raises(ValueError, match="instance"):
            oauth.resolve_endpoint(oauth.token_endpoint, {"instance": bad})


async def test_full_pass_then_unchanged_then_changes(fake: FakeServiceNow) -> None:
    fake.article(110, workflow_state="draft")
    fake.article(111, valid_to="2020-01-01")
    fake.ticket(210, sys_updated_on="2020-01-01 00:00:00")
    items, cursor = await full(fake)
    assert set(items) == {kb(n) for n in range(101, 106)} | {inc(n) for n in (201, 202, 203)}
    assert items[kb(101)].item_type is ExternalItemType.wiki_page
    assert items[inc(201)].item_type is ExternalItemType.issue
    assert items[kb(101)].source_url.startswith("https://acme.service-now.com/kb_view.do?")

    again, _ = await full(fake, page_size=100)
    assert {key: item.content_hash for key, item in again.items()} == {
        key: item.content_hash for key, item in items.items()
    }
    quiet, cursor = await delta(fake, cursor, now=NOW + timedelta(minutes=30))
    assert quiet == {}

    rows = {
        row["sys_id"]: row for name in ("kb_knowledge", "incident") for row in fake.tables[name]
    }
    rows[sid(101)].update(text="<p>New</p>", sys_updated_on=CHANGED)
    rows[sid(102)].update(workflow_state="retired", sys_updated_on=CHANGED)
    fake.tables["incident"].remove(rows[sid(201)])
    for number, key in ((1, 201), (2, 202)):
        fake.add(
            "sys_audit_delete",
            number,
            tablename="incident",
            documentkey=sid(key),
            sys_created_on=CHANGED,
        )
    fake.add("sys_audit_delete", 3, tablename="incident", documentkey="^", sys_created_on=CHANGED)
    changes, cursor = await delta(fake, cursor, now=LATER)
    # 202 was deleted and restored; the entry without a usable key is skipped.
    assert set(changes) == {kb(101), kb(102), inc(201)}
    assert changes[kb(102)].is_deleted and changes[inc(201)].is_deleted
    changed = changes[kb(101)].item
    assert changed is not None and changed.content_hash != items[kb(101)].content_hash
    assert (await delta(fake, cursor, now=LATER + timedelta(hours=1)))[0] == {}


async def test_rows_changed_during_a_pass_are_not_lost(fake: FakeServiceNow) -> None:
    rows = fake.tables["kb_knowledge"]

    def move(count: int) -> None:
        if count == 1:
            rows[0]["sys_updated_on"] = rows[1]["sys_updated_on"] = CHANGED

    items, _ = await full(fake, between=move)
    assert len(items) == 8
    assert items[kb(102)].updated_at.hour == 12


async def test_hidden_rows_are_not_the_end(
    fake: FakeServiceNow, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake.hidden = {sid(n) for n in (101, 102, 103)}
    items, _ = await full(fake)
    assert kb(104) in items and kb(105) in items
    # Hidden rows between visible ones of the same second.
    fake.hidden = {sid(n) for n in (102, 103, 104)}
    items, _ = await full(fake, page_size=1)
    assert kb(101) in items and kb(105) in items
    monkeypatch.setattr(walker, "PROBE_LIMIT", 2)
    with pytest.raises(ConnectorContentError, match="cannot see"):
        await full(fake, page_size=1)


@pytest.mark.parametrize("hours", [-5, 5])
async def test_account_in_another_time_zone_stops_the_pass(
    fake: FakeServiceNow, hours: int
) -> None:
    _, cursor = await full(fake)
    fake.zone_hours = hours
    with pytest.raises(ConnectorContentError, match="GMT"):
        await full(fake)
    fake.tables["incident"][0]["sys_updated_on"] = CHANGED
    with pytest.raises(ConnectorContentError, match="GMT"):
        await delta(fake, cursor, now=LATER)


async def test_ignored_query_parts_stop_the_pass(fake: FakeServiceNow) -> None:
    fake.article(100, workflow_state="draft")
    fake.ignored_fields = {"workflow_state"}
    with pytest.raises(ConnectorContentError, match="whole query"):
        await full(fake)
    fake.ignored_fields = {"sys_updated_on"}
    fake.tables["kb_knowledge"][0]["sys_updated_on"] = CHANGED
    with pytest.raises(ConnectorContentError, match="whole query"):
        await full(fake, page_size=5)


async def test_newest_record_hidden_in_delta(fake: FakeServiceNow) -> None:
    _, cursor = await full(fake, tables=["incident"])
    fake.tables["incident"][-1]["sys_updated_on"] = CHANGED
    fake.hidden = {sid(203)}
    assert (await delta(fake, cursor, now=LATER, tables=["incident"]))[0] == {}
    fake.hidden = {sid(n) for n in (201, 202, 203)}
    with pytest.raises(ConnectorContentError, match="cannot see"):
        await delta(fake, cursor, now=LATER, tables=["incident"])
    fake.tables["incident"].clear()
    assert (await delta(fake, cursor, now=LATER, tables=["incident"]))[0] == {}


@pytest.mark.parametrize("problem", ["refused", "hidden"])
async def test_deletion_list_is_optional(fake: FakeServiceNow, problem: str) -> None:
    _, cursor = await full(fake)
    entry = {"tablename": "incident", "documentkey": sid(201), "sys_created_on": CHANGED}
    fake.add("sys_audit_delete", 900, **entry)
    if problem == "refused":
        fake.status["sys_audit_delete"] = 403
    else:
        fake.hidden = {sid(900)}
    assert (await delta(fake, cursor, now=LATER))[0] == {}


async def test_refused_table_fails_the_pass(fake: FakeServiceNow) -> None:
    fake.status["incident"] = 403
    with pytest.raises(ConnectorPermissionError, match="incident"):
        await full(fake)


@pytest.mark.parametrize("change", ["settings", "base", "damaged"])
async def test_a_delta_that_cannot_tell_everything_asks_for_a_full_pass(
    fake: FakeServiceNow, change: str
) -> None:
    _, cursor = await full(fake)
    config: dict[str, Any] = {"ticket_reader_roles": ["itil"]} if change == "settings" else {}
    if change == "base":
        fake.tables["kb_knowledge_base"][0]["active"] = "false"
    if change == "damaged":
        cursor["started_at"] = "x"
    page = await adapter_for(fake, LATER).delta_sync(**call_arguments(cursor, 5, None, config))
    assert (page.items, page.next_cursor, page.has_more) == ([], None, False)
    assert page.full_pass_needed
    items, _ = await full(fake, now=LATER, **config)
    assert (kb(101) in items) is (change != "base")


async def test_connections_with_the_same_token_share_no_text(fake: FakeServiceNow) -> None:
    """Two organizations on one instance: each call reads ServiceNow again for its own scope."""
    adapter = adapter_for(fake)
    ours = credential(connection_scope="org-a:1")
    theirs = credential(connection_scope="org-b:2")
    call = {"provider_item_id": kb(101), "mime_type": None}
    first = await adapter.download_file_content(**call, decrypted_credential=ours)
    assert first is not None and b"Body 101" in first[0]
    fake.hidden = {sid(101)}
    assert await adapter.download_file_content(**call, decrypted_credential=theirs) is None
    assert shared_state(adapter) == []


async def test_moved_article_leaves_a_chosen_base(fake: FakeServiceNow) -> None:
    fake.base(2, can=(50,))
    fake.article(120, base=2)
    config = {"knowledge_base_ids": [sid(1)], "tables": ["kb_knowledge"]}
    items, cursor = await full(fake, **config)
    assert kb(120) not in items
    fake.tables["kb_knowledge"][0].update(kb_knowledge_base=sid(2), sys_updated_on=CHANGED)
    changes, _ = await delta(fake, cursor, now=LATER, **config)
    assert {key: entry.is_deleted for key, entry in changes.items()} == {kb(101): True}


async def test_a_job_for_one_source_is_refused(fake: FakeServiceNow) -> None:
    with pytest.raises(ConnectorContentError, match="as a whole"):
        await full(fake, source=f"kb:{sid(1)}")


async def test_delta_with_many_changes_reads_every_page(fake: FakeServiceNow) -> None:
    _, cursor = await full(fake)
    for table in ("kb_knowledge", "incident"):
        for row in fake.tables[table]:
            row["sys_updated_on"] = CHANGED
    changes, _ = await delta(fake, cursor, page_size=1, now=LATER)
    assert len(changes) == 8
    assert not any(entry.is_deleted for entry in changes.values())


def test_default_clock_is_utc() -> None:
    assert plugin.ADAPTER._now().utcoffset() == timedelta(0)


async def test_a_damaged_cursor_starts_the_pass_again(fake: FakeServiceNow) -> None:
    _, cursor = await full(fake)
    adapter = adapter_for(fake)
    base: dict[str, Any] = {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "decrypted_credential": credential(),
        "page_size": 5,
    }
    for bad in ({"mode": "full"}, {**cursor, "position": ["x"]}, {**cursor, "mode": "delta"}):
        page = await adapter.list_items(**base, cursor=bad)
        assert (page.items, page.has_more) == ([], True)
        assert page.next_cursor is not None and page.next_cursor["step"] == 0
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await adapter.list_items(**base, cursor={**cursor, "step": 9})
    base["decrypted_credential"] = credential(tables=["incident", "problem"])
    with pytest.raises(ConnectorContentError, match="settings changed"):
        await adapter.list_items(**base, cursor=cursor)


async def test_large_answers_are_split_and_a_huge_record_is_marked(
    fake: FakeServiceNow, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 6_000)
    fake.tables["kb_knowledge"][2]["text"] = "x" * 5_000
    items, _ = await full(fake, page_size=5)
    assert len(items) == 8
    first = items[kb(103)].content_hash
    adapter = adapter_for(fake)
    with pytest.raises(ConnectorContentError, match="too large"):
        await adapter.download_file_content(
            provider_item_id=kb(103), mime_type=None, decrypted_credential=credential()
        )
    fake.tables["kb_knowledge"][2]["sys_updated_on"] = CHANGED
    assert (await full(fake, page_size=5))[0][kb(103)].content_hash != first


async def test_a_page_that_does_not_move_on_is_an_error(fake: FakeServiceNow) -> None:
    """The same waiting row again and again: an error, not an endless loop."""
    fake.hidden = {sid(101)}
    fake.tables["kb_knowledge"] = fake.tables["kb_knowledge"][:3]

    def flicker(table: str, params: dict[str, str]) -> httpx.Response | None:
        """The first row shows only in the wide look, never in a page."""
        limit = params["sysparm_limit"]
        if table != "kb_knowledge" or limit == str(walker.PROBE_LIMIT):
            fake.hidden = set()
        else:
            fake.hidden = {sid(n) for n in (101, 102, 103)}
        return None

    fake.before = flicker
    with pytest.raises(ConnectorContentError, match="whole query"):
        await full(fake, page_size=1)


async def test_download_gives_the_hashed_text(fake: FakeServiceNow) -> None:
    from app.domains.connectors.sdk.content_hash import hash_text

    items, _ = await full(fake)
    adapter = adapter_for(fake)
    config = {"mime_type": "text/plain", "decrypted_credential": credential()}
    for key in (kb(101), inc(201)):
        found = await adapter.download_file_content(provider_item_id=key, **config)
        assert found is not None
        content, name, mime = found
        assert hash_text(content.decode()) == items[key].content_hash
        assert (name.endswith(".txt"), mime) == (True, "text/plain")
    fake.tables["kb_knowledge"][0]["workflow_state"] = "retired"
    assert await adapter.download_file_content(provider_item_id=kb(101), **config) is None
    assert await adapter.download_file_content(provider_item_id=inc(999), **config) is None
    for bad in ("sys_user:" + sid(1), "incident:a^b", "incident"):
        with pytest.raises(ConnectorContentError, match="not a ServiceNow item"):
            await adapter.download_file_content(provider_item_id=bad, **config)
