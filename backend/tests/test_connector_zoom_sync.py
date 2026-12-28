"""Full pass, changes, deletions, interrupted runs, and downloads."""

from __future__ import annotations

import json
from datetime import date, timedelta
from itertools import pairwise
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.zoom import state as state_module
from app.domains.connectors.providers.zoom.plugin import ADAPTER, PROVIDER_KEY
from app.domains.connectors.providers.zoom.registration import REGISTRATION
from app.domains.connectors.providers.zoom.state import SyncState
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)
from tests.test_connector_zoom_fake import (
    CONNECTION,
    ORG,
    VTT,
    FakeZoom,
    credential,
    delta_page,
    delta_run,
    download,
    full_pass,
    meeting,
    text_file,
)

_LIST = "/v2/users/me/recordings"


def ids(items: list[Any]) -> list[str]:
    return [item.provider_item_id for item in items]


def test_registration_asks_for_the_smallest_scopes() -> None:
    assert REGISTRATION.key == PROVIDER_KEY
    assert ADAPTER is not None
    assert REGISTRATION.oauth is not None
    scopes = REGISTRATION.oauth.allowed_scopes
    assert len(scopes) == 3
    assert all(":read:" in scope for scope in scopes)
    assert not any(scope.endswith((":admin", ":master")) for scope in scopes)


async def test_contract_suite() -> None:
    await run_adapter_contract_suite(
        FakeZoom("a").adapter,
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=credential(),
    )


async def test_full_pass_then_quiet_change_edit_and_deletion() -> None:
    fake = FakeZoom("a", "b", "c")
    fake.size = 2
    items, cursor = await full_pass(fake)
    assert ids(items) == ["a", "b", "c"]
    assert {(str(i.organization_id), str(i.connection_id)) for i in items} == {(ORG, CONNECTION)}
    assert "Meeting" not in json.dumps(cursor)

    changes, page = await delta_run(fake, json.loads(json.dumps(cursor)))
    assert [change.item.content_hash for change in changes if change.item] == [
        item.content_hash for item in items
    ]
    assert not page.full_pass_needed

    fake.meetings["a"]["recording_files"][0]["file_size"] = 61
    fake.meetings["b"]["recording_files"] = []
    del fake.meetings["c"]
    fake.meetings["d"] = meeting("d")
    assert page.next_cursor is not None
    changes, page = await delta_run(fake, page.next_cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [
        ("a", False),
        ("d", False),
        ("b", True),
        ("c", True),
    ]
    assert changes[0].item is not None
    assert changes[0].item.content_hash != items[0].content_hash

    assert page.next_cursor is not None
    changes, _ = await delta_run(fake, page.next_cursor)
    assert not any(change.is_deleted for change in changes), "deleted twice"


async def test_the_whole_history_is_read_in_ranges_zoom_accepts() -> None:
    fake = FakeZoom()
    await full_pass(fake, history_months=12)
    ranges = [
        (date.fromisoformat(r.url.params["from"]), date.fromisoformat(r.url.params["to"]))
        for r in fake.requests
        if r.url.path == _LIST
    ]
    assert ranges[0][1] - ranges[-1][0] == timedelta(days=365)
    assert all(timedelta(0) < last - first <= timedelta(days=28) for first, last in ranges)
    assert all(newer[0] == older[1] for newer, older in pairwise(ranges))
    assert {r.url.params["recording_source_type"] for r in fake.requests if r.url.query} == {
        "cloud_recording_only"
    }


async def test_lost_cursor_asks_for_a_full_pass() -> None:
    changes, page = await delta_run(FakeZoom("a"), {"v": 0})
    assert [c.provider_item_id for c in changes] == ["a"]
    assert page.full_pass_needed


async def test_too_many_meetings_leave_deletions_to_full_passes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(state_module, "MAX_TRACKED", 1)
    fake = FakeZoom("a", "b")
    _, cursor = await full_pass(fake)
    assert cursor["seen"] == []
    del fake.meetings["b"]
    changes, page = await delta_run(fake, cursor)
    assert not any(change.is_deleted for change in changes)
    assert page.full_pass_needed


async def test_another_account_replaces_the_first_one() -> None:
    """Signed in again as somebody else in the middle of a run, and between two runs."""
    fake = FakeZoom("a", "b")
    fake.size = 1
    first = await delta_page(fake, SyncState.start("x", date(2026, 1, 1), 1).to_cursor())
    assert first.next_cursor is not None
    assert first.next_cursor["resets"] == 1
    _, cursor = await full_pass(fake)
    fake.me["id"] = "host-2"
    fake.meetings = {"z": meeting("z", host_id="host-2")}
    changes, page = await delta_run(fake, cursor)
    assert [(c.provider_item_id, c.is_deleted) for c in changes] == [
        ("z", False),
        ("a", True),
        ("b", True),
    ]
    assert not page.full_pass_needed


async def test_much_missing_asks_for_a_full_pass() -> None:
    fake = FakeZoom(*(f"m{number}" for number in range(40)))
    _, cursor = await full_pass(fake)
    listed = dict(fake.meetings)
    fake.meetings = {}
    changes, page = await delta_run(fake, cursor)
    assert changes == [] and page.full_pass_needed, "an empty answer removes nothing by itself"
    # Fewer than half are believed.
    fake.meetings = dict(list(listed.items())[19:])
    changes, page = await delta_run(fake, cursor)
    assert sum(change.is_deleted for change in changes) == 19 and not page.full_pass_needed


async def test_changed_settings_restart_a_full_pass_and_forget_nothing() -> None:
    fake = FakeZoom("a", "b")
    fake.size = 1
    args: dict[str, Any] = {
        "organization_id": ORG,
        "connection_id": CONNECTION,
        "external_source_id": None,
        "provider_source_id": None,
        "page_size": 1,
    }
    page = await fake.adapter.list_items(**args, decrypted_credential=credential(), cursor={})
    del fake.meetings["a"]
    items, cursor = await full_pass(fake, page.next_cursor, history_months=2)
    assert ids(items) == ["b"]
    changes, _ = await delta_run(fake, cursor, history_months=2)
    assert [c.provider_item_id for c in changes if c.is_deleted] == ["a"]


async def test_expired_page_token_reads_the_weeks_again() -> None:
    fake = FakeZoom("a", "b")
    fake.size = 1
    refusals = [1]

    def answer(request: httpx.Request) -> httpx.Response:
        if "next_page_token" in request.url.params and refusals:
            refusals.pop()
            return httpx.Response(400, json={"code": 300, "message": "token expired"})
        return fake._list(request)

    fake.instead[_LIST] = answer
    items, cursor = await full_pass(fake)
    assert set(ids(items)) == {"a", "b"}
    assert cursor["resets"] == 1

    refusals.extend([1] * 10)
    with pytest.raises(ConnectorProviderUnavailableError, match="keeps changing"):
        await full_pass(fake)


@pytest.mark.parametrize(("status", "code"), [(400, 300), (404, 1001)])
async def test_a_refused_list_is_no_empty_list(status: int, code: int) -> None:
    fake = FakeZoom()
    fake.reply(_LIST, status, {"code": code})
    with pytest.raises(ConnectorPermissionError):
        await full_pass(fake)


@pytest.mark.parametrize(
    "body",
    [
        {"meetings": []},
        {"next_page_token": ""},
        {"meetings": ["text"], "next_page_token": ""},
        {"meetings": [], "next_page_token": "same"},
        {"meetings": [{"recording_files": [text_file()]}], "next_page_token": ""},
    ],
)
async def test_an_incomplete_page_never_ends_the_list(body: dict[str, Any]) -> None:
    fake = FakeZoom()
    fake.reply(_LIST, 200, body)
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake)


async def test_without_a_known_person_nothing_is_read() -> None:
    fake = FakeZoom("a")
    del fake.me["id"]
    with pytest.raises(ConnectorProviderUnavailableError):
        await full_pass(fake)
    with pytest.raises(ConnectorAuthError):
        await full_pass(FakeZoom("a"), access_token=" ")


async def test_a_new_host_closes_the_item_with_the_next_change() -> None:
    fake = FakeZoom("a")
    items, cursor = await full_pass(fake)
    fake.meetings["a"]["host_id"] = "host-2"
    changes, _ = await delta_run(fake, cursor)
    assert changes[0].item is not None and changes[0].item.access is not None
    assert changes[0].item.access.mode is ItemAccessMode.unknown
    assert changes[0].item.content_hash == items[0].content_hash


async def test_download_joins_the_parts_in_order() -> None:
    fake = FakeZoom("a")
    single = await download(fake, "a")
    assert single is not None and b"Part" not in single[0]
    fake.requests.clear()
    late = text_file("t2", recording_start="2026-01-02T04:00:00Z")
    fake.meetings["a"]["recording_files"] = [late, text_file("t1")]
    assert await download(fake, "a") == (
        b"Meeting a\n\nMeeting date: 2026-01-02 03:04 UTC\n\n"
        b"Part 1\n\n[00:00:01] Olga: hello\n\nPart 2\n\n[00:00:01] Olga: hello\n",
        "transcript.txt",
        "text/plain",
    )
    assert fake.paths()[1:] == ["/rec/download/t1", "/rec/download/t2"]


async def test_silent_recording_makes_no_document() -> None:
    fake = FakeZoom("a")
    fake.reply("/rec/download/t1", 200, text="WEBVTT\n")
    assert await download(fake, "a") is None


async def test_unusable_recordings_are_problems_of_one_item() -> None:
    fake = FakeZoom("a", "none", "many", "other")
    fake.meetings["none"]["recording_files"] = []
    fake.meetings["many"]["recording_files"] = [text_file(str(n)) for n in range(21)]
    fake.meetings["other"]["uuid"] = "a"
    fake.reply("/rec/download/t1", 200, text="<html>Sign in</html>")
    for uuid in ("a", "none", "many", "other", "missing"):
        with pytest.raises(ConnectorContentError):
            await download(fake, uuid)


async def test_the_size_limit_counts_all_parts(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = FakeZoom("a")
    fake.meetings["a"]["recording_files"] = [text_file("t1"), text_file("t2")]
    limit = "app.domains.connectors.providers.zoom.adapter.MAX_TRANSCRIPT_BYTES"
    monkeypatch.setattr(limit, 2 * len(VTT))
    assert await download(fake, "a") is not None
    monkeypatch.setattr(limit, 2 * len(VTT) - 1)
    with pytest.raises(ConnectorContentError, match="too large"):
        await download(fake, "a")
