"""Full pass, changes, deletions, interrupted runs, errors, and downloads."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import datetime, timedelta
from itertools import pairwise
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.gong import adapter as adapter_module
from app.domains.connectors.providers.gong import client as client_module
from app.domains.connectors.providers.gong import state as state_module
from app.domains.connectors.providers.gong.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.gong.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
)
from tests.test_connector_gong_fake import (
    BASE,
    CALLS,
    CONNECTION,
    NOW,
    ORG,
    TRANSCRIPTS,
    FakeGong,
    call,
    credential,
    delta_run,
    download,
    full_pass,
    not_found,
)


class Time:
    def __init__(self) -> None:
        self.now = NOW
        self.slept: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)


@pytest.fixture(autouse=True)
def time(monkeypatch: pytest.MonkeyPatch) -> Time:
    clock = Time()
    monkeypatch.setattr(asyncio, "sleep", clock.sleep)
    monkeypatch.setattr(adapter_module, "now", lambda: clock.now)
    return clock


def ids(items: list[Any]) -> list[str]:
    return [item.provider_item_id for item in items]


def once(answer: httpx.Response) -> Callable[[httpx.Request], httpx.Response | None]:
    answers = [answer]
    return lambda _: answers.pop() if answers else None


def test_registration_reads_only_and_never_media() -> None:
    assert REGISTRATION.key == PROVIDER_KEY
    assert ADAPTER is not None
    assert REGISTRATION.oauth is not None
    scopes = REGISTRATION.oauth.allowed_scopes
    assert len(scopes) == 5
    assert all(":read" in scope and "media" not in scope for scope in scopes)


def test_the_real_clock_has_a_time_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.undo()
    assert adapter_module.now().tzinfo is not None


async def test_contract_suite() -> None:
    await run_adapter_contract_suite(
        FakeGong(call("1")).adapter,
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


# -- full pass ---------------------------------------------------------------------------------


async def test_full_pass_reads_every_window_of_the_history() -> None:
    fake = FakeGong(call("1", 1), call("2", 40), call("3", 80), call("4", 200))
    fake.size = 1
    items, _ = await full_pass(fake, history_months=3)
    assert sorted(ids(items)) == ["1", "2", "3"]
    windows = [
        (body["filter"]["fromDateTime"], body["filter"]["toDateTime"]) for body in fake.asked(CALLS)
    ]
    assert windows[0][1] == "2026-06-30T12:00:00Z"
    assert all(later[1] == earlier[0] for earlier, later in pairwise(windows))
    assert {body["filter"]["workspaceId"] for body in fake.asked(CALLS)} == {"7"}
    assert all(str(r.url).startswith(f"{BASE}/v2/") for r in fake.requests)


async def test_pages_of_a_window_and_a_repeat_give_the_same_hashes() -> None:
    fake = FakeGong(*(call(str(n)) for n in range(5)))
    fake.size = 2
    first, _ = await full_pass(fake)
    again, _ = await full_pass(fake)
    assert ids(first) == ["0", "1", "2", "3", "4"]
    assert [i.content_hash for i in first] == [i.content_hash for i in again]


async def test_many_quiet_months_end_a_step_and_not_the_pass() -> None:
    fake = FakeGong(call("1", 350))
    page = await fake.adapter.list_items(
        organization_id=ORG,
        connection_id=CONNECTION,
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=credential(history_months=12),
        cursor={},
        page_size=100,
    )
    assert (page.items, page.has_more) == ([], True)
    assert len(fake.asked(CALLS)) == 6
    items, _ = await full_pass(fake, history_months=12)
    assert ids(items) == ["1"]


async def test_calls_without_speech_are_left_out() -> None:
    items, _ = await full_pass(FakeGong(call("1", language="zxx"), call("2")))
    assert ids(items) == ["2"]


async def test_a_workspace_that_is_gone_does_not_look_like_an_empty_one() -> None:
    fake = FakeGong(call("1"))
    _, cursor = await full_pass(fake)
    fake.workspaces = [{"id": "8", "name": "Other"}]
    with pytest.raises(ConnectorPermissionError, match="does not exist"):
        await full_pass(fake)
    with pytest.raises(ConnectorPermissionError, match="does not exist"):
        await delta_run(fake, cursor)


async def test_a_full_pass_starts_over_when_the_settings_change() -> None:
    fake = FakeGong(call("1", 1), call("2", 40))
    _, cursor = await full_pass(fake)
    items, _ = await full_pass(fake, cursor, history_months=2)
    assert ids(items) == ["1", "2"]


async def test_an_expired_cursor_reads_only_its_window_again() -> None:
    fake = FakeGong(call("1", 1), call("2", 2), call("3", 40))
    fake.size = 1
    refused = [httpx.Response(400, json={"errors": ["cursor expired"]})]

    def expire(request: httpx.Request) -> httpx.Response | None:
        return refused.pop() if refused and b'"cursor"' in request.content else None

    fake.instead[CALLS] = expire
    items, _ = await full_pass(fake, history_months=2)
    assert sorted(set(ids(items))) == ["1", "2", "3"]


async def test_a_cursor_that_always_expires_is_an_outage() -> None:
    fake = FakeGong(call("1"), call("2"))
    fake.size = 1
    fake.instead[CALLS] = lambda r: httpx.Response(400) if b'"cursor"' in r.content else None
    with pytest.raises(ConnectorProviderUnavailableError, match="expiring"):
        await full_pass(fake)
    fake.reply(CALLS, 400)
    with pytest.raises(ConnectorPermissionError, match="refused"):
        await full_pass(fake)


# -- changes -----------------------------------------------------------------------------------


async def test_changes_report_new_edited_and_deleted_calls(time: Time) -> None:
    fake = FakeGong(call("1"), call("2"), call("3", 25))
    before, cursor = await full_pass(fake)
    del fake.calls["2"]
    fake.calls["1"]["metaData"]["title"] = "Another title"
    fake.add(call("4", 0.5))
    time.now += timedelta(hours=1)
    changes, last = await delta_run(fake, cursor)
    assert {c.provider_item_id for c in changes if c.is_deleted} == {"2"}
    found = {c.provider_item_id: c.item for c in changes if c.item}
    assert set(found) == {"1", "4"}
    assert found["1"] is not None and found["1"].content_hash != before[0].content_hash
    assert not last.full_pass_needed
    # The old call was not asked for, so nothing is said about it.
    assert last.next_cursor is not None
    changes, _ = await delta_run(fake, last.next_cursor)
    assert not [c for c in changes if c.is_deleted]


async def test_calls_that_became_too_old_for_the_list_are_not_deleted(time: Time) -> None:
    fake = FakeGong(call("1", 13.9), call("2", 1))
    _, cursor = await full_pass(fake)
    time.now += timedelta(hours=20)
    changes, _ = await delta_run(fake, cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [("2", False)]


async def test_many_missing_calls_ask_for_a_full_pass() -> None:
    fake = FakeGong(*(call(str(n)) for n in range(30)))
    _, cursor = await full_pass(fake)
    fake.calls.clear()
    changes, last = await delta_run(fake, cursor)
    assert changes == []
    assert last.full_pass_needed


async def test_too_many_calls_to_remember(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(state_module, "MAX_TRACKED", 2)
    fake = FakeGong(*(call(str(n)) for n in range(4)))
    fake.size = 3
    _, cursor = await full_pass(fake)
    assert cursor["seen"] is None
    del fake.calls["0"]
    changes, last = await delta_run(fake, cursor)
    assert not [c for c in changes if c.is_deleted]
    assert not last.full_pass_needed


async def test_the_whole_history_is_looked_at_once_a_day(time: Time) -> None:
    fake = FakeGong(call("1"))
    _, cursor = await full_pass(fake)
    time.now += timedelta(hours=23)
    _, last = await delta_run(fake, cursor)
    assert not last.full_pass_needed
    time.now += timedelta(hours=1)
    assert last.next_cursor is not None
    _, last = await delta_run(fake, last.next_cursor)
    assert last.full_pass_needed


async def test_changes_go_on_after_a_restart_and_notice_other_settings() -> None:
    fake = FakeGong(call("1"), call("2"), call("3"))
    _, cursor = await full_pass(fake)
    fake.size = 1
    del fake.calls["3"]
    changes, _ = await delta_run(fake, cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [
        ("1", False),
        ("2", False),
        ("3", True),
    ]
    for config in ({"history_months": 2}, {"api_base_url": "https://us-2.api.gong.io"}):
        _, last = await delta_run(fake, cursor, **config)
        assert last.full_pass_needed and last.items == []


async def test_a_call_without_a_time_is_listed_but_not_followed() -> None:
    fake = FakeGong(call("1"))
    entry = fake.calls["1"]
    del entry["metaData"]["started"]
    fake.reply(CALLS, 200, json={"records": {}, "calls": [entry]})
    items, cursor = await full_pass(fake)
    assert items[0].updated_at == datetime.fromisoformat("1970-01-01T00:00:00Z")
    assert cursor["seen"] == {}


# -- errors ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "body", "error", "text"),
    [
        (401, {"errors": ["Invalid token"]}, ConnectorAuthError, "Connect again"),
        (401, {"errors": ["missing api:calls:read:extensive"]}, ConnectorPermissionError, "scope"),
        (403, {}, ConnectorPermissionError, "refused"),
        (400, {}, ConnectorPermissionError, "refused"),
        (404, {"message": "no route"}, ConnectorProviderUnavailableError, "404"),
        (408, {}, ConnectorProviderUnavailableError, "408"),
        (302, {}, ConnectorProviderUnavailableError, "302"),
        (500, {}, ConnectorProviderUnavailableError, "500"),
        (200, [], ConnectorProviderUnavailableError, "unexpected"),
        (200, {"records": {}}, ConnectorProviderUnavailableError, "incomplete"),
        (200, {"records": {}, "calls": ["x"]}, ConnectorProviderUnavailableError, "incomplete"),
        (200, {"calls": []}, ConnectorProviderUnavailableError, "incomplete"),
        (200, {"records": {"cursor": 5}, "calls": []}, ConnectorProviderUnavailableError, "page"),
        (200, {"records": {}, "calls": [{}]}, ConnectorProviderUnavailableError, "without an id"),
        (
            200,
            {"records": {}, "calls": [{"metaData": {"id": "../1"}}]},
            ConnectorProviderUnavailableError,
            "without an id",
        ),
    ],
)
async def test_errors(status: int, body: Any, error: type[Exception], text: str) -> None:
    fake = FakeGong()
    fake.reply(CALLS, status, json=body, headers={"location": "https://evil.example.test/"})
    with pytest.raises(error, match=text) as caught:
        await full_pass(fake)
    assert "token" not in str(caught.value).lower()
    assert {r.url.host for r in fake.requests} == {"us-1.api.gong.io"}


async def test_unreadable_answer_and_lost_connection() -> None:
    fake = FakeGong()
    fake.reply(CALLS, 200, text="<html>")
    with pytest.raises(ConnectorProviderUnavailableError, match="unreadable"):
        await full_pass(fake)

    def lost(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no route", request=request)

    fake.instead[CALLS] = lost
    with pytest.raises(ConnectorProviderUnavailableError, match="unreachable"):
        await full_pass(fake)


async def test_a_list_that_repeats_or_breaks_off_is_never_taken_for_the_end() -> None:
    fake = FakeGong(call("1"))
    page = {"records": {"cursor": "same"}, "calls": [call("1")]}
    fake.reply(CALLS, 200, json=page)
    with pytest.raises(ConnectorProviderUnavailableError, match="repeated"):
        await full_pass(fake)
    fake.instead[CALLS] = lambda r: (
        not_found("No calls found") if b'"cursor"' in r.content else httpx.Response(200, json=page)
    )
    with pytest.raises(ConnectorProviderUnavailableError, match="too early"):
        await full_pass(fake)


async def test_a_list_without_end_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "_MAX_PAGES", 2)
    fake = FakeGong()
    fake.users = [{"id": str(n)} for n in range(5)]
    fake.size = 1
    with pytest.raises(ConnectorProviderUnavailableError, match="does not end"):
        await fake.adapter.fetch_group_members(
            group_ids=["all:7"], decrypted_credential=credential()
        )


async def test_limits_short_ones_are_waited_out_once(time: Time) -> None:
    fake = FakeGong(call("1"))
    fake.instead[CALLS] = once(httpx.Response(429, headers={"retry-after": "4"}))
    items, _ = await full_pass(fake)
    assert ids(items) == ["1"]
    assert 4 in time.slept
    fake.reply(CALLS, 429, headers={"retry-after": "7200"})
    time.slept.clear()
    with pytest.raises(ConnectorRateLimitError) as caught:
        await full_pass(fake)
    assert caught.value.retry_after_seconds == 7200
    assert max(time.slept) < 1, "a long limit belongs to the engine"


# -- downloads ---------------------------------------------------------------------------------


async def test_one_request_reads_the_transcripts_of_many_calls() -> None:
    fake = FakeGong(*(call(str(n)) for n in range(20)))
    items, _ = await full_pass(fake)
    fake.requests.clear()
    for item in items:
        found = await download(fake, item.provider_item_id)
        assert isinstance(found, Download)
        content, name, mime = found
        assert f"words {item.provider_item_id}\n".encode() in content
        assert (name, mime) == ("transcript.txt", "text/plain")
        assert found.access == item.access
    assert [r.url.path for r in fake.requests] == [TRANSCRIPTS, CALLS]


async def test_a_transcript_that_comes_later_is_found_by_a_later_run() -> None:
    fake = FakeGong(call("1"), call("2"), call("3"))
    late = fake.transcripts.pop("2")
    _, cursor = await full_pass(fake)
    assert await download(fake, "2") is None
    assert b"words 1" in (await download(fake, "1"))[0]
    assert b"words 3" in (await download(fake, "3"))[0]
    fake.transcripts["2"] = late
    changes, _ = await delta_run(fake, cursor)
    assert "2" in [c.provider_item_id for c in changes]
    assert b"words 2" in (await download(fake, "2"))[0]


async def test_what_was_read_before_a_listing_is_not_used_after_it() -> None:
    fake = FakeGong(call("1"), call("2"))
    _, cursor = await full_pass(fake)
    await download(fake, "1")  # brings the text of "2" along
    fake.add(call("2", isPrivate=True), ("s-Olga", 0, "a secret"))
    await delta_run(fake, cursor)
    found = await download(fake, "2")
    assert b"a secret" in found[0]
    assert [reader.provider_id for reader in found.access.readers] == ["own:7:11"]


async def test_texts_of_two_connections_stay_apart() -> None:
    fake = FakeGong(call("1"), call("2"))
    await full_pass(fake)
    await download(fake, "1")
    fake.requests.clear()
    await download(fake, "2", connection="another")
    assert fake.asked(TRANSCRIPTS) == [{"filter": {"callIds": ["2"]}}]


async def test_what_was_forgotten_is_read_alone() -> None:
    fake = FakeGong(call("1"), call("2"), call("3"))
    await full_pass(fake)
    await download(fake, "1")
    fake.adapter._library._ready._entries.clear()
    fake.requests.clear()
    assert b"words 2" in (await download(fake, "2"))[0]
    assert fake.asked(TRANSCRIPTS) == [{"filter": {"callIds": ["2"]}}]


async def test_a_call_of_another_workspace_is_closed() -> None:
    fake = FakeGong(call("1", workspaceId="8"))
    assert (await download(fake, "1")).access.mode is ItemAccessMode.unknown


async def test_a_call_deleted_between_text_and_readers_gives_no_text() -> None:
    fake = FakeGong(call("1"))
    fake.calls.clear()
    fake.transcripts["1"] = []
    assert await download(fake, "1") is None


async def test_a_call_nobody_spoke_in_has_no_document() -> None:
    fake = FakeGong(call("1"))
    fake.transcripts["1"] = []
    assert await download(fake, "1") is None


async def test_an_unclear_answer_for_many_calls_asks_for_the_one() -> None:
    fake = FakeGong(call("1"), call("2"))
    await full_pass(fake)
    fake.instead[TRANSCRIPTS] = once(not_found("something is not ready"))
    assert b"words 1" in (await download(fake, "1"))[0]
    assert [b["filter"]["callIds"] for b in fake.asked(TRANSCRIPTS)] == [["1", "2"], ["1"]]


async def test_new_missing_calls_in_every_answer_end() -> None:
    fake = FakeGong(*(call(str(n)) for n in range(1, 6)))
    await full_pass(fake)
    fake.instead[TRANSCRIPTS] = lambda r: (
        None if b'["1"]' in r.content else not_found(r.content.decode().split('"')[-2])
    )
    assert b"words 1" in (await download(fake, "1"))[0]
    assert len(fake.asked(TRANSCRIPTS)) == 4


async def test_too_much_for_one_answer_is_read_one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeGong(call("1"), call("2"))
    await full_pass(fake)
    monkeypatch.setattr(client_module, "_MAX_BYTES", 2000)
    fake.transcripts["2"] = fake.transcripts["2"] * 100
    assert b"words 1" in (await download(fake, "1"))[0]
    with pytest.raises(ConnectorContentError, match="hand out"):
        await download(fake, "2")


async def test_an_answer_about_other_calls_is_not_used() -> None:
    fake = FakeGong(call("1"), call("2"))
    fake.reply(CALLS, 200, json={"records": {}, "calls": [call("2")]})
    with pytest.raises(ConnectorContentError, match="hand out"):
        await download(fake, "1")
    with pytest.raises(ConnectorContentError, match="not a Gong call"):
        await download(fake, "../users")


# -- choosing ----------------------------------------------------------------------------------


async def test_workspaces_to_choose_from() -> None:
    fake = FakeGong()
    fake.workspaces = [{"id": "7", "name": "Sales"}, {"id": "8"}, {"name": "no id"}]
    page = await fake.adapter.discover_sources(decrypted_credential=credential(workspaces=None))
    assert [(s.provider_source_id, s.name) for s in page.sources] == [
        ("7", "Sales"),
        ("8", "Workspace"),
    ]
    assert page.next_cursor is None
    page = await fake.adapter.discover_sources(decrypted_credential=credential(), query="SAL")
    assert [s.provider_source_id for s in page.sources] == ["7"]
