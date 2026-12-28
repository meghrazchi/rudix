"""Microsoft Teams connector: full pass, delta run, download, against a fake Graph."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.microsoft_teams import adapter as adapter_module
from app.domains.connectors.providers.microsoft_teams import delta_pass
from app.domains.connectors.providers.microsoft_teams.adapter import MicrosoftTeamsAdapter
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorRateLimitError,
)

TEAM = "11111111-1111-4111-8111-111111111111"
GENERAL = f"{TEAM}/19:general@thread.tacv2"
RANDOM = f"{TEAM}/19:random@thread.tacv2"
NOW = datetime(2026, 6, 1, 12, tzinfo=UTC)
TOKEN = "placeholder"
BASE = "https://graph.microsoft.com/v1.0"
IDS = {"organization_id": str(uuid4()), "connection_id": str(uuid4()), "external_source_id": None}


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def message(number: int, text: str, at: datetime, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "replyToId": None,
        "messageType": "message",
        "createdDateTime": iso(at),
        "lastModifiedDateTime": iso(at),
        "deletedDateTime": None,
        "subject": None,
        "from": {"user": {"displayName": "Ann"}},
        "body": {"contentType": "text", "content": text},
        "attachments": [],
        **extra,
    }


class FakeGraph:
    """Channels with posts and replies; delta tokens are positions in a change log."""

    def __init__(self) -> None:
        self.now = NOW
        self.posts: dict[str, dict[str, dict[str, Any]]] = {GENERAL: {}, RANDOM: {}}
        self.types = {GENERAL: "standard", RANDOM: "standard"}
        self.log: list[tuple[str, str]] = []
        self.page = 2
        self.calls: list[str] = []
        self.overrides: list[Callable[[httpx.Request], httpx.Response | None]] = []
        self.delta_reports = True
        self.adapter = MicrosoftTeamsAdapter(
            transport=httpx.MockTransport(self.handle), now=lambda: self.now
        )
        self.full_pass_needed = False

    # -- content --

    def post(self, number: int, text: str, at: datetime | None = None, key: str = GENERAL) -> None:
        self.posts[key][str(number)] = {
            **message(number, text, at or self.now),
            "replies": [],
        }
        self.log.append((key, str(number)))

    def reply(self, root: int, number: int, text: str, key: str = GENERAL) -> dict[str, Any]:
        row = message(number, text, self.now, replyToId=str(root))
        self.posts[key][str(root)]["replies"].insert(0, row)
        self.log.append((key, str(root)))
        return row

    def touch(self, row: dict[str, Any], root: int, **changes: Any) -> None:
        row.update(lastModifiedDateTime=iso(self.now), **changes)
        self.log.append((GENERAL, str(root)))

    def chain(self, key: str) -> list[dict[str, Any]]:
        def active(post: dict[str, Any]) -> str:
            return max(m["lastModifiedDateTime"] for m in (post, *post["replies"]))

        return sorted(self.posts[key].values(), key=active, reverse=True)

    # -- HTTP --

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert request.url.host == "graph.microsoft.com"
        self.calls.append(str(request.url))
        for override in list(self.overrides):
            if (answer := override(request)) is not None:
                return answer
        path = unquote(urlsplit(str(request.url)).path)
        query = {k: v[0] for k, v in parse_qs(urlsplit(str(request.url)).query).items()}
        parts = path.removeprefix("/v1.0/teams/").split("/")
        key = f"{parts[0]}/{parts[2]}"
        if key not in self.posts:
            return httpx.Response(404, json={"error": {"code": "NotFound"}})
        rest = parts[3:]
        url = str(request.url).split("?")[0]
        if not rest:
            return httpx.Response(
                200, json={"id": parts[2], "displayName": "Gen", "membershipType": self.types[key]}
            )
        if rest[1:] == ["delta"]:
            return self.delta(key, url, query)
        if len(rest) == 1:
            start = int(query.get("$skiptoken", 0))
            chain = self.chain(key)
            body: dict[str, Any] = {"value": chain[start : start + self.page]}
            if start + self.page < len(chain):
                body["@odata.nextLink"] = f"{url}?$skiptoken={start + self.page}"
            return httpx.Response(200, json=body)
        post = self.posts[key].get(rest[1])
        if post is None:
            return httpx.Response(404, json={})
        if len(rest) == 3:
            return httpx.Response(200, json={"value": post["replies"]})
        return httpx.Response(200, json={k: v for k, v in post.items() if k != "replies"})

    def delta(self, key: str, url: str, query: dict[str, str]) -> httpx.Response:
        start = int(query.get("$deltatoken") or query.get("$skiptoken") or 0)
        window = self.log[start : start + self.page]
        found = [self.posts[k][n] for k, n in window if k == key and n in self.posts[k]]
        body: dict[str, Any] = {"value": found if self.delta_reports else []}
        end = start + len(window)
        kind = "@odata.nextLink" if end < len(self.log) else "@odata.deltaLink"
        token = "$skiptoken" if end < len(self.log) else "$deltatoken"
        body[kind] = f"{url}?{token}={end}"
        return httpx.Response(200, json=body)

    # -- runs, with the cursor rules of the sync engine --

    async def full(self, channels: list[str], **config: Any) -> tuple[dict[str, Any], dict]:
        cursor: dict = {}
        items: dict[str, Any] = {}
        while True:
            page = await self.adapter.list_items(
                **IDS,
                provider_source_id=None,
                decrypted_credential=credential(channels, **config),
                cursor=cursor,
                page_size=100,
            )
            items.update({item.provider_item_id: item for item in page.items})
            if not page.has_more:
                assert page.next_cursor is None and cursor
                return items, cursor
            cursor = json.loads(json.dumps(page.next_cursor))

    async def delta_run(
        self, cursor: dict, channels: list[str], **config: Any
    ) -> tuple[dict[str, Any], set[str], dict]:
        items: dict[str, Any] = {}
        deleted: set[str] = set()
        while True:
            page = await self.adapter.delta_sync(
                **IDS,
                provider_source_id=None,
                decrypted_credential=credential(channels, **config),
                cursor=cursor,
                page_size=100,
            )
            for change in page.items:
                if change.is_deleted:
                    deleted.add(change.provider_item_id)
                else:
                    items[change.provider_item_id] = change.item
            cursor = json.loads(json.dumps(page.next_cursor or {}))
            self.full_pass_needed = page.full_pass_needed
            if not page.has_more:
                return items, deleted, cursor
            assert not page.full_pass_needed

    async def text(self, item_id: str) -> str:
        found = await self.adapter.download_file_content(
            provider_item_id=item_id, mime_type=None, decrypted_credential=credential([])
        )
        assert found is not None
        assert found[2] == "text/plain"
        return found[0].decode()


def credential(channels: list[str], **config: Any) -> dict[str, Any]:
    return {
        "access_token": TOKEN,
        "connection_scope": "org-a:1",
        "channel_ids": channels,
        **config,
    }


def answer_once(
    match: Callable[[str], bool], response: Callable[[], httpx.Response]
) -> Callable[[httpx.Request], httpx.Response | None]:
    used: list[bool] = []

    def override(request: httpx.Request) -> httpx.Response | None:
        if used or not match(str(request.url)):
            return None
        used.append(True)
        return response()

    return override


@pytest.fixture
def graph() -> FakeGraph:
    return FakeGraph()


async def test_contract_suite(graph: FakeGraph) -> None:
    graph.post(1, "hello")
    await run_adapter_contract_suite(
        graph.adapter,
        organization_id=IDS["organization_id"] or "",
        connection_id=IDS["connection_id"] or "",
        credential=credential([GENERAL]),
    )


async def test_full_pass_reads_threads_inside_the_window(graph: FakeGraph) -> None:
    for number in range(1, 6):
        graph.post(number, f"post {number}", NOW - timedelta(days=number))
    graph.reply(3, 30, "an answer")
    for number in range(80, 86):
        graph.post(number, "ancient", NOW - timedelta(days=900))
    graph.post(9, "other channel", key=RANDOM)
    items, cursor = await graph.full([GENERAL, RANDOM])
    assert set(items) == {*(f"{GENERAL}/{n}" for n in range(1, 6)), f"{RANDOM}/9"}
    assert (cursor["phase"], cursor["started_at"]) == ("full", NOW.isoformat())
    item = items[f"{GENERAL}/3"]
    assert item.item_type == "thread"
    assert item.metadata["reply_count"] == 1
    assert item.updated_at == NOW
    assert item.access.readers[0].provider_id == TEAM
    # Ordered pages of old threads end the listing: the last of them is never requested.
    assert not any("skiptoken=10" in call for call in graph.calls)
    assert "Ann (2026-06-01 12:00 UTC):\nan answer" in await graph.text(f"{GENERAL}/3")
    again, _ = await graph.full([GENERAL, RANDOM])
    assert {k: v.content_hash for k, v in again.items()} == {
        k: v.content_hash for k, v in items.items()
    }


async def test_full_pass_does_not_trust_an_unordered_page(graph: FakeGraph) -> None:
    old = NOW - timedelta(days=900)
    unordered = [
        {**message(1, "old", old), "replies": []},
        {**message(2, "newer", NOW - timedelta(days=1)), "replies": []},
    ]
    following = f"{BASE}/teams/{TEAM}/channels/19:general@thread.tacv2/messages?$skiptoken=0"
    graph.post(3, "behind it")
    graph.overrides.append(
        answer_once(
            lambda url: "expand" in url,
            lambda: httpx.Response(200, json={"value": unordered, "@odata.nextLink": following}),
        )
    )
    items, _ = await graph.full([GENERAL])
    assert set(items) == {f"{GENERAL}/2", f"{GENERAL}/3"}


async def test_full_pass_keeps_a_thread_that_moves_while_paging(graph: FakeGraph) -> None:
    for number in range(1, 7):
        graph.post(number, f"post {number}", NOW - timedelta(days=number))

    def move(request: httpx.Request) -> None:
        if "skiptoken=2" in unquote(str(request.url)) and not graph.posts[GENERAL]["6"]["replies"]:
            graph.now = NOW + timedelta(minutes=1)
            graph.reply(6, 60, "bump")

    graph.overrides.append(move)
    items, _ = await graph.full([GENERAL])
    assert len(items) == 6
    assert items[f"{GENERAL}/6"].metadata["reply_count"] == 1


async def test_only_standard_channels_are_read(graph: FakeGraph) -> None:
    graph.post(1, "open")
    graph.post(2, "secret", key=RANDOM)
    for kind in ("private", "shared", "unknownFutureValue"):
        graph.types[RANDOM] = kind
        items, cursor = await graph.full([GENERAL, RANDOM])
        assert set(items) == {f"{GENERAL}/1"}
        changed, _, idle = await graph.delta_run(cursor, [GENERAL, RANDOM])
        assert not any(key.startswith(RANDOM) for key in changed)
        assert idle["channels"][RANDOM]["link"] is None
    assert not any("random" in call and "messages" in call for call in graph.calls)


async def test_full_pass_failures_never_look_complete(graph: FakeGraph) -> None:
    for channels in ([], ["not-a-channel"]):
        with pytest.raises(ConnectorContentError):
            await graph.full(channels)
    with pytest.raises(ConnectorPermissionError):
        await graph.full([f"{TEAM}/19:gone@thread.tacv2"])
    _, cursor = await graph.full([GENERAL])
    with pytest.raises(ConnectorContentError, match="changed during"):
        await graph.adapter.list_items(
            **IDS,
            provider_source_id=RANDOM,
            decrypted_credential=credential([GENERAL]),
            cursor=cursor,
            page_size=10,
        )
    graph.types[GENERAL] = None  # type: ignore[assignment]
    with pytest.raises(ConnectorContentError, match="membership type"):
        await graph.full([GENERAL])


@pytest.mark.parametrize("delta_reports", [True, False])
async def test_delta_run_sees_reply_edit_and_deletion(
    graph: FakeGraph, delta_reports: bool
) -> None:
    """Also when the delta query itself stays silent: the list of recent threads catches it."""
    graph.delta_reports = delta_reports
    for number in range(1, 6):
        graph.post(number, f"post {number}", NOW - timedelta(days=30 + number))
    items, cursor = await graph.full([GENERAL])
    before = items[f"{GENERAL}/5"].content_hash

    graph.now = NOW + timedelta(hours=1)
    changed, deleted, cursor = await graph.delta_run(cursor, [GENERAL])
    # The first round may repeat threads of the full pass, never with another hash.
    assert all(v.content_hash == items[k].content_hash for k, v in changed.items())
    assert deleted == set()
    changed, _, cursor = await graph.delta_run(cursor, [GENERAL])
    assert changed == {}

    graph.now = NOW + timedelta(hours=2)
    answer = graph.reply(5, 50, "first answer")
    graph.touch(graph.posts[GENERAL]["4"], 4, deletedDateTime=iso(graph.now), body={})
    changed, deleted, cursor = await graph.delta_run(cursor, [GENERAL])
    assert set(changed) == {f"{GENERAL}/5"}
    assert deleted == {f"{GENERAL}/4"}
    with_reply = changed[f"{GENERAL}/5"].content_hash
    assert with_reply != before

    graph.now = NOW + timedelta(hours=3)
    graph.touch(answer, 5, body={"contentType": "text", "content": "better answer"})
    changed, _, cursor = await graph.delta_run(cursor, [GENERAL])
    assert "better answer" in await graph.text(f"{GENERAL}/5")
    assert changed[f"{GENERAL}/5"].content_hash not in {with_reply, before}

    graph.now = NOW + timedelta(hours=4)
    graph.touch(answer, 5, deletedDateTime=iso(graph.now))
    changed, deleted, _ = await graph.delta_run(cursor, [GENERAL])
    assert changed[f"{GENERAL}/5"].content_hash == before
    assert deleted == set()


async def test_first_delta_request_continues_from_the_start_of_the_full_pass(
    graph: FakeGraph,
) -> None:
    _, cursor = await graph.full([GENERAL])
    await graph.delta_run(cursor, [GENERAL])
    first = next(call for call in graph.calls if "/delta" in call)
    assert "lastModifiedDateTime gt 2026-06-01T11:50:00.000Z" in unquote(first)


async def test_threads_only_the_delta_names_are_read_one_by_one(graph: FakeGraph) -> None:
    old = NOW - timedelta(days=60)
    for number in range(1, 9):
        graph.post(number, f"post {number}", old)
    _, cursor = await graph.full([GENERAL])
    _, _, cursor = await graph.delta_run(cursor, [GENERAL])
    # Reported as changed without a newer time; and one reported thread is gone meanwhile.
    graph.log += [(GENERAL, str(number)) for number in range(1, 8)]

    def lost(request: httpx.Request) -> httpx.Response | None:
        return httpx.Response(404, json={}) if request.url.path.endswith("/messages/7") else None

    graph.overrides.append(lost)
    changed, deleted, _ = await graph.delta_run(cursor, [GENERAL])
    assert set(changed) == {f"{GENERAL}/{number}" for number in range(1, 7)}
    assert deleted == {f"{GENERAL}/7"}


@pytest.mark.parametrize(
    ("status", "code"), [(410, "Gone"), (404, "syncStateNotFound"), (400, "BadRequest")]
)
async def test_lost_delta_position_loses_nothing(graph: FakeGraph, status: int, code: str) -> None:
    for number in range(1, 6):
        graph.post(number, f"post {number}", NOW - timedelta(days=number))
    _, cursor = await graph.full([GENERAL])
    _, _, cursor = await graph.delta_run(cursor, [GENERAL])
    assert not graph.full_pass_needed
    graph.now = NOW + timedelta(days=3)
    graph.reply(5, 50, "while the token was lost")
    graph.touch(graph.posts[GENERAL]["1"], 1, deletedDateTime=iso(graph.now))
    graph.overrides.append(
        answer_once(
            lambda url: "/delta" in url,
            lambda: httpx.Response(status, json={"error": {"code": code}}),
        )
    )
    changed, deleted, _ = await graph.delta_run(cursor, [GENERAL])
    # The changes arrive at once; what vanished without a trace needs the full pass.
    assert set(changed) == {f"{GENERAL}/5"}
    assert deleted == {f"{GENERAL}/1"}
    assert graph.full_pass_needed


async def test_lost_position_in_one_channel_is_remembered_to_the_end(graph: FakeGraph) -> None:
    _, cursor = await graph.full([GENERAL, RANDOM])
    _, _, cursor = await graph.delta_run(cursor, [GENERAL, RANDOM])
    graph.overrides.append(answer_once(lambda url: "/delta" in url, lambda: httpx.Response(410)))
    await graph.delta_run(cursor, [GENERAL, RANDOM])
    assert graph.full_pass_needed


async def test_refused_first_delta_request_falls_back_to_the_list(graph: FakeGraph) -> None:
    graph.post(1, "one", NOW - timedelta(days=9))
    _, cursor = await graph.full([GENERAL])
    graph.now = NOW + timedelta(days=1)
    graph.reply(1, 10, "answer")
    graph.overrides.append(
        lambda request: httpx.Response(400) if "/delta" in str(request.url) else None
    )
    changed, _, cursor = await graph.delta_run(cursor, [GENERAL])
    assert set(changed) == {f"{GENERAL}/1"}
    assert not graph.full_pass_needed
    assert cursor["channels"][GENERAL] == {"since": graph.now.isoformat(), "link": None}


async def test_a_cursor_that_does_not_fit_asks_for_a_full_pass(graph: FakeGraph) -> None:
    _, cursor = await graph.full([GENERAL])
    calls = len(graph.calls)

    async def ask(cursor: dict, channels: list[str]) -> None:
        assert await graph.delta_run(cursor, channels) == ({}, set(), {})
        assert graph.full_pass_needed

    await ask({"token": "unknown"}, [GENERAL])
    await ask(cursor, [RANDOM])
    await ask(cursor, [GENERAL, RANDOM])
    await ask({"phase": "delta", "states": {GENERAL: {}}}, [RANDOM])
    graph.now = NOW + timedelta(days=210)
    await ask(cursor, [GENERAL])
    assert len(graph.calls) == calls


async def test_unreadable_chosen_channel_stops_the_delta_run(graph: FakeGraph) -> None:
    _, cursor = await graph.full([GENERAL])
    del graph.posts[GENERAL]
    with pytest.raises(ConnectorPermissionError, match="Choose the channels again"):
        await graph.delta_run(cursor, [GENERAL])


async def test_delta_round_needs_an_end_link(graph: FakeGraph) -> None:
    _, cursor = await graph.full([GENERAL])
    graph.overrides.append(
        answer_once(lambda url: "/delta" in url, lambda: httpx.Response(200, json={"value": []}))
    )
    with pytest.raises(ConnectorContentError, match="delta link"):
        await graph.delta_run(cursor, [GENERAL])


async def test_download_reads_the_thread_when_the_text_is_not_kept(
    graph: FakeGraph, monkeypatch: pytest.MonkeyPatch
) -> None:
    graph.post(1, "a long enough text")
    await graph.full([GENERAL])  # kept, and the next listing must not leave it behind
    monkeypatch.setattr(adapter_module, "_MAX_KEPT_TEXT_LENGTH", 10)
    graph.reply(1, 2, "answer")
    items, _ = await graph.full([GENERAL])
    item_id = f"{GENERAL}/1"
    assert hash_text(await graph.text(item_id)) == items[item_id].content_hash
    # The engine waits and tries again, so a refusal is passed on.
    graph.overrides.append(lambda request: httpx.Response(429, headers={"Retry-After": "30"}))
    with pytest.raises(ConnectorRateLimitError):
        await graph.text(item_id)


async def test_kept_text_never_reaches_another_connection(graph: FakeGraph) -> None:
    """Two organizations signed in with the same account: same token, separate memory."""
    graph.post(1, "ours")
    await graph.full([GENERAL])
    graph.overrides.append(lambda request: httpx.Response(404))

    async def read(scope: str) -> Any:
        return await graph.adapter.download_file_content(
            provider_item_id=f"{GENERAL}/1",
            mime_type=None,
            decrypted_credential=credential([GENERAL], connection_scope=scope),
        )

    assert await read("org-b:2") is None
    found = await read("org-a:1")
    assert found is not None and b"ours" in found[0]


async def test_download_without_a_document(graph: FakeGraph) -> None:
    for item_id in ("page:1", f"{GENERAL}/abc", f"{GENERAL}/404"):
        assert (
            await graph.adapter.download_file_content(
                provider_item_id=item_id, mime_type=None, decrypted_credential=credential([])
            )
            is None
        )


def test_delta_reach_stays_inside_eight_months() -> None:
    assert delta_pass.DELTA_REACH < timedelta(days=240)
