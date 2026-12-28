"""Miro connector: pure parts, the client, and the adapter against handwritten answers."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.miro import boards, walk
from app.domains.connectors.providers.miro.access import board_access
from app.domains.connectors.providers.miro.adapter import MiroConnectorAdapter
from app.domains.connectors.providers.miro.client import MiroClient, rows
from app.domains.connectors.providers.miro.config import parse_board, parse_config
from app.domains.connectors.providers.miro.normalizer import (
    MAX_TEXT_CHARS,
    Section,
    board_document,
    board_hash,
    board_url,
    plain,
    sections,
    timestamp,
)
from app.domains.connectors.providers.miro.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

ORG, TEAM, BOARD = "4000", "3000", "uXjBoard1="
Handler = Callable[[httpx.Request], httpx.Response]


def credential(**extra: Any) -> dict[str, Any]:
    return {
        "access_token": "placeholder",
        "team_id": TEAM,
        "boards": [BOARD],
        "connection_scope": "org:conn",
        **extra,
    }


def board(board_id: str = BOARD, team: str = TEAM, **sharing: str) -> dict[str, Any]:
    policy = {"teamAccess": "private", "organizationAccess": "private", "access": "private"}
    return {
        "id": board_id,
        "name": "Roadmap",
        "team": {"id": team},
        "policy": {"sharingPolicy": {**policy, **sharing}},
    }


def item(item_id: str, kind: str, y: float = 0, x: float = 0, **data: Any) -> dict[str, Any]:
    return {"id": item_id, "type": kind, "data": data, "position": {"x": x, "y": y}}


class Miro:
    """Answers by path; a value that is an int is that status."""

    def __init__(self, **extra: Any) -> None:
        self.calls: list[httpx.Request] = []
        self.answers: dict[str, Any] = {
            f"/v2/boards/{BOARD}": board(),
            f"/v2/boards/{BOARD}/items": {"data": [item("1", "text", content="hello")]},
            **extra,
        }

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request)
        key = request.url.path
        if request.url.host != "api.miro.com":
            key = request.url.host
        answer = self.answers.get(key, 404)
        if callable(answer):
            return answer(request)
        if isinstance(answer, int):
            return httpx.Response(answer, json={})
        if isinstance(answer, bytes):
            return httpx.Response(200, content=answer)
        return httpx.Response(200, json=answer)


def adapter(handler: Handler) -> MiroConnectorAdapter:
    return MiroConnectorAdapter(transport=httpx.MockTransport(handler))


async def listed(
    target: MiroConnectorAdapter, cred: dict[str, Any], cursor: dict[str, Any] | None = None
) -> Any:
    return await target.list_items(
        organization_id=str(uuid4()),
        connection_id=str(uuid4()),
        external_source_id=None,
        provider_source_id=None,
        decrypted_credential=cred,
        cursor=cursor or {},
        page_size=10,
    )


async def delta(target: MiroConnectorAdapter, cred: dict[str, Any], cursor: dict[str, Any]) -> Any:
    return await target.delta_sync(
        organization_id=str(uuid4()),
        connection_id=str(uuid4()),
        external_source_id=str(uuid4()),
        provider_source_id=None,
        decrypted_credential=cred,
        cursor=cursor,
        page_size=10,
    )


async def download(target: MiroConnectorAdapter, item_id: str, **extra: Any) -> Any:
    return await target.download_file_content(
        provider_item_id=item_id, mime_type=None, decrypted_credential=credential(**extra)
    )


# -- settings -------------------------------------------------------------------------


def test_boards_are_ids_or_links() -> None:
    assert parse_board(" uXjVA= ") == "uXjVA="
    assert parse_board("https://miro.com/app/board/uXjVA%3D/") == "uXjVA="
    for bad in (
        "https://evil.example/app/board/a/",
        "https://miro.com/app/dashboard/",
        "https://[",
        "a/b",
        "",
    ):
        with pytest.raises(ConnectorContentError):
            parse_board(bad)


@pytest.mark.parametrize(
    "extra",
    [
        {"boards": []},
        {"boards": "x"},
        {"boards": [f"b{n}" for n in range(101)]},
        {"include_documents": "yes"},
        {"max_file_size_mb": 0},
        {"max_file_size_mb": True},
    ],
)
def test_wrong_settings_are_refused(extra: dict[str, Any]) -> None:
    with pytest.raises(ConnectorContentError):
        parse_config(credential(**extra))


def test_team_comes_from_the_sign_in() -> None:
    with pytest.raises(ConnectorAuthError):
        parse_config(credential(team_id=None))
    assert parse_config(credential(), "other").boards == ("other",)
    assert REGISTRATION.oauth is not None
    assert REGISTRATION.oauth.required_scopes == ("boards:read",)


# -- access ---------------------------------------------------------------------------


def group_names(access: ItemAccess) -> set[str]:
    assert access.mode is ItemAccessMode.restricted
    return {reader.provider_id for reader in access.readers}


def test_access_follows_the_sharing_policy() -> None:
    members = f"board:{BOARD}"
    assert group_names(board_access(board(), TEAM)) == {members}
    # A link has to be known: it adds nobody, and nothing is ever public.
    assert group_names(board_access(board(access="edit"), TEAM)) == {members}
    wide = board(teamAccess="view", organizationAccess="comment")
    assert group_names(board_access(wide, TEAM)) == {members, f"team:{TEAM}", "organization"}


def test_access_is_unknown_without_a_policy() -> None:
    for broken in ({"id": "a"}, {"id": "a", "policy": {}}, {"id": "a", "policy": None}):
        assert board_access(broken, TEAM).mode is ItemAccessMode.unknown
    half = {"id": "a", "policy": {"sharingPolicy": {"access": "view"}}}
    assert board_access(half, TEAM).mode is ItemAccessMode.unknown


# -- text -----------------------------------------------------------------------------


def test_html_becomes_text() -> None:
    assert plain("<p>A &amp; <b>B</b></p><p>C<br/>D\x00</p>") == "A & B\nC\nD"
    assert plain(None) == ""


def test_reading_order_is_by_frame_row_and_column() -> None:
    found = sections(
        [
            item("1", "frame", y=500, title="Second"),
            item("2", "frame", y=0, title="First"),
            {**item("3", "sticky_note", y=10, x=200, content="right"), "parent": {"id": "2"}},
            {**item("4", "sticky_note", y=20, x=0, content="left"), "parent": {"id": "2"}},
            {**item("5", "shape", y=300, content="below"), "parent": {"id": "2"}},
            {**item("6", "text", content="lost frame"), "parent": {"id": "99"}},
            item("7", "card", y=100, title="<p>Card</p>", description="More"),
            item("8", "app_card", y=200, title="App", fields=[{"value": "v"}, "x"]),
            item("9", "image", title="not text"),
            item("10", "text", y=900, content=""),
            {"id": "11", "type": "text", "data": None, "position": {"x": "?", "y": 1e99}},
        ]
    )
    assert found == [
        Section("First", ("left", "right", "below")),
        Section("Second", ()),
        Section(None, ("lost frame", "Card\nMore", "App\nv")),
    ]


def test_moving_things_keeps_the_hash_but_a_new_frame_changes_it() -> None:
    frames = [item("1", "frame", title="A"), item("2", "frame", y=500, title="")]
    note = {**item("3", "text", content="one"), "parent": {"id": "1"}}
    other = {**item("4", "text", x=300, content="two"), "parent": {"id": "1"}}
    first = sections([*frames, note, other])
    swapped = sections([*frames, {**note, "position": {"x": 900, "y": 0}}, other])
    moved = sections([*frames, {**note, "parent": {"id": "2"}}, other])
    assert first != swapped
    assert board_hash(board(), first, cut=False) == board_hash(board(), swapped, cut=False)
    assert board_hash(board(), first, cut=False) != board_hash(board(), moved, cut=False)
    assert "Frame: Untitled frame" in board_document(board(), moved, cut=False)


def test_long_boards_say_that_they_are_cut() -> None:
    note = "(This board holds more than can be read.)"
    assert note in board_document(board(), [], cut=True)
    long = [Section(None, ("x" * (MAX_TEXT_CHARS + 5),))]
    assert note in board_document(board(), long, cut=False)


def test_times_and_links() -> None:
    assert timestamp("2026-01-02T03:04:05").tzinfo is not None
    assert timestamp("2026-01-02T03:04:05Z").hour == 3
    assert timestamp(None).year == 1970
    good = "https://miro.com/app/board/a="
    assert board_url({"id": "a=", "viewLink": good}) == good
    for bad in ("https://miro.com@evil.example/x", "javascript:x", ""):
        assert board_url({"id": "a=", "viewLink": bad}) == "https://miro.com/app/board/a=/"


# -- client ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorContentError),
        (400, ConnectorContentError),
        (408, ConnectorProviderUnavailableError),
        (302, ConnectorProviderUnavailableError),
        (500, ConnectorProviderUnavailableError),
    ],
)
async def test_errors(status: int, error: type[Exception]) -> None:
    async with MiroClient("t", transport=httpx.MockTransport(Miro(**{"/x": status}))) as client:
        with pytest.raises(error):
            await client.get("/x")


@pytest.mark.parametrize(
    ("headers", "low", "high"),
    [
        ({"X-RateLimit-Reset": "+30"}, 30, 31),
        ({"X-RateLimit-Reset": "1"}, 1, 1),
        ({"X-RateLimit-Reset": "+999999"}, 3600, 3600),
        ({"X-RateLimit-Reset": "nan", "Retry-After": "7"}, 7, 7),
        ({}, 60, 60),
    ],
)
async def test_limits_name_the_wait(headers: dict[str, str], low: int, high: int) -> None:
    sent = {
        name: str(int(time.time()) + int(value[1:])) if value.startswith("+") else value
        for name, value in headers.items()
    }
    handler = Miro(**{"/x": lambda request: httpx.Response(429, headers=sent)})
    async with MiroClient("t", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ConnectorRateLimitError) as caught:
            await client.get("/x")
    assert low <= caught.value.retry_after_seconds <= high


async def test_answers_must_be_json_objects_of_a_limited_size() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    huge = b"x" * (9 * 1024 * 1024)
    handler = Miro(**{"/text": b"<html>", "/list": b"[]", "/huge": huge, "/down": refuse})
    async with MiroClient("t", transport=httpx.MockTransport(handler)) as client:
        for path in ("/text", "/list", "/down"):
            with pytest.raises(ConnectorProviderUnavailableError):
                await client.get(path)
        with pytest.raises(ConnectorContentError):
            await client.get("/huge")
    for data in ({}, {"data": [1]}):
        with pytest.raises(ConnectorProviderUnavailableError):
            rows(data)
    with pytest.raises(ConnectorAuthError):
        MiroClient("")


@pytest.mark.parametrize(
    "address",
    [
        "http://r.miro.com/a",
        "https://evil.example/a",
        "https://miro.com.evil.example/a",
        "https://user@r.miro.com/a",
        "https://r.miro.com:8443/a",
        "https://r.miro.com:x/a",
        "https://evil.example\\@r.miro.com/a",
        "",
    ],
)
async def test_files_come_from_miro_hosts_only(address: str) -> None:
    handler = Miro()
    async with MiroClient("t", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ConnectorContentError):
            await client.download(address, 10)
    assert handler.calls == []


async def test_file_host_gets_no_token_and_no_redirect_is_followed() -> None:
    handler = Miro(**{"r.miro.com": b"data", "s.miro.com": 403, "t.miro.com": 302})
    async with MiroClient("t", transport=httpx.MockTransport(handler)) as client:
        assert await client.download("https://r.miro.com/f?sig=1", 10) == b"data"
        assert "authorization" not in handler.calls[-1].headers
        with pytest.raises(ConnectorContentError):
            await client.download("https://r.miro.com/f", 2)
        # The file host saying no is about the file, not about the sign-in.
        with pytest.raises(ConnectorContentError):
            await client.download("https://s.miro.com/f", 10)
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.download("https://t.miro.com/f", 10)


@pytest.mark.parametrize(
    "address",
    [
        "https://evil.example/v2/boards/uXjBoard1=/resources/55",
        "http://api.miro.com/v2/boards/uXjBoard1=/resources/55",
        "https://api.miro.com/v2/boards/other/resources/55",
        "https://api.miro.com/v2/boards/uXjBoard1=/resources/55/../../x",
    ],
)
async def test_resource_address_must_belong_to_the_board(address: str) -> None:
    handler = Miro()
    async with MiroClient("t", transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ConnectorContentError):
            await client.resource(address, f"/v2/boards/{BOARD}")
    assert handler.calls == []


# -- passes ---------------------------------------------------------------------------


async def test_contract_and_full_pass_then_delta() -> None:
    document = item("55", "document", title="Notes.pdf")
    handler = Miro(**{f"/v2/boards/{BOARD}/items": {"data": [document]}})
    target = adapter(handler)
    await run_adapter_contract_suite(
        target, organization_id=str(uuid4()), connection_id=str(uuid4()), credential=credential()
    )
    page = await listed(target, credential())
    assert [i.provider_item_id for i in page.items] == [f"board:{BOARD}", f"file:{BOARD}:55"]
    assert page.has_more and page.next_cursor["phase"] == "done"
    assert (await listed(target, credential(), page.next_cursor)).items == []
    again = await delta(target, credential(), page.next_cursor)
    assert [c.item.content_hash for c in again.items] == [i.content_hash for i in page.items]
    off = credential(include_documents=False)
    assert len((await listed(target, off)).items) == 1
    assert (await delta(target, off, page.next_cursor)).full_pass_needed
    assert (await delta(target, credential(), {})).full_pass_needed
    with pytest.raises(ConnectorContentError):
        await listed(target, off, page.next_cursor)


async def test_delta_over_several_boards_and_missing_items() -> None:
    other = "uXjBoard2="
    handler = Miro(
        **{
            f"/v2/boards/{other}": board(other),
            f"/v2/boards/{other}/items": {"data": []},
        }
    )
    target = adapter(handler)
    cred = credential(boards=[BOARD, other])
    first = await listed(target, cred)
    done = (await listed(target, cred, first.next_cursor)).next_cursor
    done["seen"].append("file:gone:1")
    one = await delta(target, cred, done)
    assert one.has_more
    two = await delta(target, cred, one.next_cursor)
    assert [c.provider_item_id for c in two.items if c.is_deleted] == ["file:gone:1"]
    done["seen"] += [f"file:gone:{n}" for n in range(30)]
    one = await delta(target, cred, done)
    two = await delta(target, cred, one.next_cursor)
    assert two.full_pass_needed and not any(c.is_deleted for c in two.items)


@pytest.mark.parametrize(
    "answers",
    [
        {f"/v2/boards/{BOARD}": 404},
        {f"/v2/boards/{BOARD}": 403},
        {f"/v2/boards/{BOARD}": board(team="999")},
        {f"/v2/boards/{BOARD}/items": 403},
    ],
)
async def test_no_board_at_all_stops_the_run(answers: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        await listed(adapter(Miro(**answers)), credential())


async def test_gone_boards_are_passed_over() -> None:
    gone = [f"a{n}" for n in range(6)]
    target = adapter(Miro())
    cred = credential(boards=[*gone, BOARD])
    first = await listed(target, cred)
    assert first.items == [] and first.next_cursor["at"] == 5
    assert len((await listed(target, cred, first.next_cursor)).items) == 1


async def test_a_strange_board_or_list_is_not_believed(monkeypatch: pytest.MonkeyPatch) -> None:
    for answers in (
        {f"/v2/boards/{BOARD}": {"id": BOARD}},
        {f"/v2/boards/{BOARD}/items": {"data": [{"type": "text"}]}},
        {f"/v2/boards/{BOARD}/items": {"data": [], "cursor": "same"}},
    ):
        with pytest.raises(ConnectorProviderUnavailableError):
            await listed(adapter(Miro(**answers)), credential())
    monkeypatch.setattr(boards, "MAX_ITEM_PAGES", 1)
    more = {"data": [item("1", "text", content="a")], "cursor": "next"}
    handler = Miro(**{f"/v2/boards/{BOARD}/items": more})
    content, _, _ = await download(adapter(handler), f"board:{BOARD}")
    assert b"holds more than can be read" in content


async def test_too_many_files_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(walk, "MAX_SEEN", 0)
    with pytest.raises(ConnectorContentError):
        await listed(adapter(Miro()), credential())
