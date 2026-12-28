"""Trello connector: cards, access, paging, errors, and where the token may go.

Answers come from the simulated Trello through ``httpx.MockTransport``; no network.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.trello import access, client, config, normalizer, reader
from app.domains.connectors.providers.trello.adapter import TrelloConnectorAdapter
from app.domains.connectors.providers.trello.client import trello_client
from app.domains.connectors.providers.trello.registration import REGISTRATION
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
    Download,
)
from tests.connector_simulation.providers.trello import (
    ADMIN,
    DEALS,
    HANDBOOK,
    LEA,
    OTHER,
    ROADMAP,
    SECRET,
    TIM,
    VERA,
    WORKSPACE,
    Trello,
)
from tests.connector_simulation.wire import Call

ORG, CONNECTION = str(uuid4()), str(uuid4())
Hook = Callable[[httpx.Request], httpx.Response | None]


class Harness:
    """The simulated Trello behind a mock transport; ``hook`` may answer in its place."""

    def __init__(self) -> None:
        self.trello = Trello("alpha")
        self.hook: Hook = lambda request: None
        self.requests: list[httpx.Request] = []
        self.adapter = TrelloConnectorAdapter(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.hook(request) or self.trello.answer(Call.of(request))

    def credential(self, **settings: Any) -> dict[str, Any]:
        return {
            "service_account_json": self.trello.key_fields(),
            "board_ids": [ROADMAP, DEALS, HANDBOOK],
            **settings,
        }

    def call(self, **more: Any) -> dict[str, Any]:
        return {
            "organization_id": ORG,
            "connection_id": CONNECTION,
            "external_source_id": None,
            "provider_source_id": None,
            "decrypted_credential": self.credential(),
            "cursor": {},
            "page_size": 2,
            **more,
        }

    async def pass_(self, kind: str = "list_items", **more: Any) -> dict[str, Any]:
        items: dict[str, Any] = {}
        cursor: dict = {}
        for _ in range(50):
            page = await getattr(self.adapter, kind)(**self.call(cursor=cursor, **more))
            for row in page.items:
                item = row if kind == "list_items" else row.item
                items[item.provider_item_id] = item
            if not page.has_more:
                return items
            cursor = json.loads(json.dumps(page.next_cursor))
        raise AssertionError("the pass never ends")

    async def download(self, item_id: str, **settings: Any) -> Any:
        return await self.adapter.download_file_content(
            provider_item_id=item_id,
            mime_type=None,
            decrypted_credential=self.credential(**settings),
        )


@pytest.fixture
def trello() -> Harness:
    return Harness()


def on(path: str, response: httpx.Response) -> Hook:
    return lambda request: response if request.url.path == path else None


def readers(item: Any) -> set[tuple[str, str]]:
    return {(r.kind.value, r.provider_id) for r in item.access.readers}


async def test_contract(trello: Harness) -> None:
    await run_adapter_contract_suite(
        trello.adapter,
        organization_id=ORG,
        connection_id=CONNECTION,
        credential=trello.credential(),
    )


async def test_full_pass_and_delta_agree(trello: Harness) -> None:
    full = await trello.pass_()
    assert set(full) == set(trello.trello.expected)
    delta = await trello.pass_("delta_sync")
    assert {k: v.content_hash for k, v in delta.items()} == {
        k: v.content_hash for k, v in full.items()
    }
    last = await trello.adapter.delta_sync(**trello.call(page_size=100))
    while last.has_more:
        assert not last.full_pass_needed
        last = await trello.adapter.delta_sync(**trello.call(cursor=last.next_cursor))
    assert last.full_pass_needed


async def test_key_and_token_are_only_in_the_header(trello: Harness) -> None:
    items = await trello.pass_()
    for item_id in items:
        await trello.download(item_id)
    fields = trello.trello.key_fields()
    for request in trello.requests:
        assert request.method == "GET" and request.url.host == "api.trello.com"
        assert all(value not in str(request.url) for value in fields.values())
        assert request.headers["authorization"].startswith("OAuth oauth_consumer_key=")


async def test_access(trello: Harness) -> None:
    items = await trello.pass_()
    offer = items[trello.trello.restricts()]
    assert readers(offer) == {("user", ADMIN), ("user", LEA)}
    by_board = {item.metadata["board_id"]: item for item in items.values()}
    assert readers(by_board[ROADMAP]) == {
        ("user", TIM),
        ("user", LEA),
        ("group", f"workspace:{WORKSPACE}"),
    }
    assert by_board[HANDBOOK].access == ItemAccess.public()
    groups = await trello.adapter.fetch_group_members(
        group_ids=[f"workspace:{WORKSPACE}", "something else", f"workspace:{OTHER}"],
        decrypted_credential=trello.credential(),
    )
    assert [(g.group_id, {m.provider_id for m in g.members}) for g in groups] == [
        (f"workspace:{WORKSPACE}", {ADMIN, VERA}),
        (f"workspace:{OTHER}", set()),
    ]
    assert (
        await trello.adapter.fetch_group_members(
            group_ids=[], decrypted_credential=trello.credential()
        )
        == []
    )


async def test_unreadable_members_stay_closed(trello: Harness) -> None:
    denied = httpx.Response(401, text="unauthorized permission requested")
    trello.hook = on(f"/1/boards/{DEALS}/memberships", denied)
    items = await trello.pass_()
    assert items[trello.trello.restricts()].access == ItemAccess.unknown()
    trello.hook = on(f"/1/organizations/{WORKSPACE}/memberships", denied)
    assert (
        await trello.adapter.fetch_group_members(
            group_ids=[f"workspace:{WORKSPACE}"], decrypted_credential=trello.credential()
        )
        == []
    )


@pytest.mark.parametrize(
    ("level", "workspace", "mode", "count"),
    [
        ("private", WORKSPACE, ItemAccessMode.restricted, 1),
        ("org", WORKSPACE, ItemAccessMode.restricted, 2),
        ("enterprise", WORKSPACE, ItemAccessMode.restricted, 2),
        ("org", None, ItemAccessMode.restricted, 1),
        ("public", WORKSPACE, ItemAccessMode.public_in_source, 0),
        ("observers", WORKSPACE, ItemAccessMode.unknown, 0),
        (None, WORKSPACE, ItemAccessMode.unknown, 0),
    ],
)
def test_board_levels(
    level: str | None, workspace: str | None, mode: ItemAccessMode, count: int
) -> None:
    rows = [{"idMember": ADMIN, "memberType": "admin"}, {"idMember": VERA, "memberType": "ghost"}]
    board = {"prefs": {"permissionLevel": level} if level else None, "idOrganization": workspace}
    found = access.board_access(board, rows)
    assert (found.mode, len(found.readers)) == (mode, count)
    assert access.board_access(board, None).mode is not ItemAccessMode.restricted


def test_group_ids() -> None:
    assert access.workspace_of(access.workspace_group(WORKSPACE)) == WORKSPACE
    assert access.workspace_of("workspace:../x") is None
    assert access.workspace_of(WORKSPACE) is None
    assert access.workspace_people([{"idMember": TIM, "memberType": "observer"}]) == []
    assert access.workspace_people([{"idMember": TIM, "memberType": "normal"}]) == [
        AccessPrincipal.user(TIM)
    ]


async def test_another_workspace_stays_closed(trello: Harness) -> None:
    trello.trello.boards[HANDBOOK]["idOrganization"] = OTHER
    trello.trello.boards[ROADMAP]["idOrganization"] = WORKSPACE
    items = await trello.pass_()
    closed = [i for i in items.values() if i.metadata["board_id"] == HANDBOOK]
    assert closed and all(item.access == ItemAccess.unknown() for item in closed)


async def test_closed_deleted_and_empty_boards(trello: Harness) -> None:
    trello.trello.boards[ROADMAP]["closed"] = True
    del trello.trello.boards[DEALS]
    items = await trello.pass_()
    assert {i.metadata["board_id"] for i in items.values()} == {HANDBOOK}
    # An archived board can still be read, so the pass is complete without any card.
    trello.trello.boards[HANDBOOK]["closed"] = True
    assert await trello.pass_() == {}


async def test_many_empty_boards_give_empty_pages(trello: Harness) -> None:
    boards = [f"{n:024x}" for n in range(1, 6)] + [HANDBOOK]
    credential = trello.credential(board_ids=boards)
    first = await trello.adapter.list_items(**trello.call(decrypted_credential=credential))
    assert first.items == [] and first.has_more
    assert await trello.pass_(decrypted_credential=credential)


async def test_board_deleted_while_listing(trello: Harness) -> None:
    trello.hook = on(f"/1/boards/{HANDBOOK}/lists", httpx.Response(404, text="not found"))
    items = await trello.pass_()
    assert HANDBOOK not in {i.metadata["board_id"] for i in items.values()}


async def test_card_gone_after_listing(trello: Harness) -> None:
    first = trello.trello.restricts().removeprefix("card:")
    trello.hook = on(f"/1/cards/{first}", httpx.Response(404, text="not found"))
    assert f"card:{first}" not in await trello.pass_()


async def test_one_source_per_run(trello: Harness) -> None:
    items = await trello.pass_(provider_source_id=HANDBOOK)
    assert {i.metadata["board_id"] for i in items.values()} == {HANDBOOK}


async def test_settings_switch_parts_off(trello: Harness) -> None:
    credential = trello.credential(include_comments=False, include_attachments=False)
    items = await trello.pass_(decrypted_credential=credential)
    assert all(item_id.startswith("card:") for item_id in items)
    assert not any("/actions" in r.url.path for r in trello.requests)


@pytest.mark.parametrize(
    "settings",
    [
        {"board_ids": ["../x"]},
        {"board_ids": "x"},
        {"board_ids": []},
        {"board_ids": [f"{n:024x}" for n in range(101)]},
        {"file_types": ["exe"]},
        {"file_types": "pdf"},
        {"max_file_size_mb": 251},
        {"max_file_size_mb": "1"},
    ],
)
async def test_bad_settings_are_refused(trello: Harness, settings: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        await trello.adapter.list_items(
            **trello.call(decrypted_credential=trello.credential(**settings))
        )
    assert trello.requests == []


async def test_long_listing_is_read_in_parts(
    trello: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(reader, "LIST_LIMIT", 2)
    assert set(await trello.pass_()) == set(trello.trello.expected)
    monkeypatch.setattr(reader, "MAX_LIST_PAGES", 1)
    with pytest.raises(ConnectorPermissionError, match="too many cards"):
        await trello.pass_()


@pytest.mark.parametrize(
    "rows",
    [
        [{"id": "f" * 24, "idList": "x"}, {"id": "e" * 24, "idList": "x"}],
        [{"idList": "x"}],
    ],
)
async def test_listing_that_does_not_move_on(
    trello: Harness, monkeypatch: pytest.MonkeyPatch, rows: list[dict[str, str]]
) -> None:
    monkeypatch.setattr(reader, "LIST_LIMIT", 2)
    trello.hook = lambda r: (
        httpx.Response(200, json=rows) if r.url.path.endswith("/cards") else None
    )
    with pytest.raises(ConnectorProviderUnavailableError):
        await trello.pass_()


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(401, text="invalid token"), ConnectorAuthError),
        (httpx.Response(401, text="invalid key"), ConnectorAuthError),
        (httpx.Response(401, text="unauthorized permission requested"), ConnectorPermissionError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(429), ConnectorRateLimitError),
        (httpx.Response(500), ConnectorProviderUnavailableError),
        (httpx.Response(302, headers={"location": "x"}), ConnectorProviderUnavailableError),
        (httpx.Response(400), ConnectorContentError),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json={}), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(trello: Harness, response: httpx.Response, error: type[Exception]) -> None:
    trello.hook = lambda r: response if r.url.path.endswith("/memberships") else None
    if error is ConnectorAuthError:
        trello.hook = lambda r: response
    if error is ConnectorPermissionError:
        # Members that cannot be read close the board; the listing of cards stops the run.
        trello.hook = lambda r: response if r.url.path.endswith("/cards") else None
    with pytest.raises(error):
        await trello.pass_()


async def test_dead_token_with_the_words_of_a_closed_board(trello: Harness) -> None:
    trello.hook = lambda r: httpx.Response(401, text="unauthorized permission requested")
    with pytest.raises(ConnectorAuthError):
        await trello.pass_()
    assert trello.requests[-1].url.path == "/1/members/me"


async def test_network_error_and_answers_of_a_wrong_form(trello: Harness) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    trello.hook = refuse
    with pytest.raises(ConnectorProviderUnavailableError):
        await trello.pass_()
    trello.hook = lambda r: httpx.Response(200, json=[])
    with pytest.raises(ConnectorProviderUnavailableError):
        await trello.pass_()


async def test_too_large_answer(trello: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.trello.client.MAX_ANSWER_BYTES", 10)
    with pytest.raises(ConnectorContentError, match="too large"):
        await trello.pass_()


@pytest.mark.parametrize("stored", [None, {}, {"api_key": 'a"b', "api_token": "t"}])
async def test_missing_sign_in(stored: object) -> None:
    with pytest.raises(ConnectorAuthError):
        async with trello_client({"service_account_json": stored}):
            pass


async def test_downloads_carry_the_readers_of_now(trello: Harness) -> None:
    items = await trello.pass_()
    offer = trello.trello.restricts()
    got = await trello.download(offer)
    assert isinstance(got, Download) and got.access == items[offer].access
    assert got[1].endswith(".txt") and got[2] == "text/plain"
    trello.trello.restrict()
    assert readers_of(await trello.download(offer)) == {ADMIN}
    file_id = next(i for i in items if i.startswith("attachment:"))
    content, name, mime = await trello.download(file_id)
    assert (name, mime) == ("Notes.txt", "text/plain") and b"minutes" in content
    assert await trello.download(file_id, max_file_size_mb=1, file_types=["pdf"]) is None
    assert await trello.download(file_id, include_attachments=False) is None


def readers_of(download: Download) -> set[str]:
    return {reader_.provider_id for reader_ in download.access.readers}


@pytest.mark.parametrize(
    "item_id", ["card:x", f"card:{ADMIN}:{ADMIN}", f"other:{ADMIN}", f"attachment:{ADMIN}"]
)
async def test_unknown_item_ids(trello: Harness, item_id: str) -> None:
    assert await trello.download(item_id) is None
    assert trello.requests == []


@pytest.mark.parametrize("change", ["closed", "moved", "no board", "list", "board closed"])
async def test_a_card_that_left_is_not_read(trello: Harness, change: str) -> None:
    offer = trello.trello.restricts()
    card = trello.trello.cards[offer.removeprefix("card:")]
    boards: list[str] = [ROADMAP, DEALS, HANDBOOK]
    if change == "closed":
        card["closed"] = True
    elif change == "moved":
        card["idBoard"] = SECRET
    elif change == "no board":
        card["idBoard"], boards = None, []
    elif change == "list":
        trello.trello.lists[card["idList"]]["closed"] = True
    else:
        trello.trello.boards[DEALS]["closed"] = True
    with pytest.raises(ConnectorContentError):
        await trello.download(offer, board_ids=boards)


def file_of(items: dict[str, Any]) -> str:
    return next(i for i in items if i.startswith("attachment:"))


@pytest.mark.parametrize(
    "target",
    [
        "https://trellousercontent.com/signed?x=1",
        "https://a.trellousercontent.com/signed",
    ],
)
async def test_file_forwarded_within_trello_loses_the_token(trello: Harness, target: str) -> None:
    item_id = file_of(await trello.pass_())
    seen: list[httpx.Request] = []

    def hook(request: httpx.Request) -> httpx.Response | None:
        if request.url.host != "api.trello.com":
            seen.append(request)
            return httpx.Response(200, content=b"bytes")
        if "/download/" in request.url.path:
            return httpx.Response(302, headers={"location": target})
        return None

    trello.hook = hook
    assert (await trello.download(item_id))[0] == b"bytes"
    assert str(seen[0].url) == target and "authorization" not in seen[0].headers


@pytest.mark.parametrize(
    "target",
    [
        "https://evil.example.test/x",
        "https://trello.com.evil.example.test/x",
        "http://trello.com/x",
        "https://user@trello.com/x",
        "https://trello.com:8443/x",
    ],
)
async def test_file_never_leaves_trello(trello: Harness, target: str) -> None:
    item_id = file_of(await trello.pass_())
    trello.hook = lambda r: (
        httpx.Response(302, headers={"location": target}) if "/download/" in r.url.path else None
    )
    before = len(trello.requests)
    with pytest.raises(ConnectorContentError):
        await trello.download(item_id)
    assert all(r.url.host == "api.trello.com" for r in trello.requests[before:])


@pytest.mark.parametrize(
    ("response", "error"),
    [
        (httpx.Response(302, headers={"location": "again"}), ConnectorContentError),
        (httpx.Response(403), ConnectorContentError),
        (httpx.Response(401, text="invalid token"), ConnectorAuthError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
    ],
)
async def test_file_refusals(
    trello: Harness, response: httpx.Response, error: type[Exception]
) -> None:
    item_id = file_of(await trello.pass_())
    trello.hook = lambda r: (
        response if "/download/" in r.url.path or r.url.path.endswith("again") else None
    )
    with pytest.raises(error):
        await trello.download(item_id)


async def test_file_that_grew_too_large(trello: Harness) -> None:
    item_id = file_of(await trello.pass_())
    big = httpx.Response(200, content=b"x" * (1024 * 1024 + 1))
    trello.hook = lambda r: big if "/download/" in r.url.path else None
    assert await trello.download(item_id, max_file_size_mb=1) is None


async def test_sources(trello: Harness) -> None:
    trello.trello.boards[SECRET]["closed"] = True

    async def page(**more: Any) -> Any:
        return await trello.adapter.discover_sources(
            decrypted_credential=trello.credential(), **more
        )

    first = await page(page_size=2)
    rest = await page(page_size=2, cursor=first.next_cursor)
    names = [s.name for s in first.sources + rest.sources]
    assert names == sorted(names) and len(names) == 3 and rest.next_cursor is None
    assert all(name.endswith("(Company alpha)") for name in names)
    assert [s.provider_source_id for s in (await page(query="DEALS")).sources] == [DEALS]
    rows = [{"id": "x"}, {"id": ROADMAP, "closed": True}, {"id": DEALS, "name": ""}]
    trello.hook = lambda r: httpx.Response(200, json=rows)
    assert [s.name for s in (await page()).sources] == ["Board"]


def test_text_is_stable_and_ordered() -> None:
    card = {
        "id": "0" * 24,
        "name": "  ",
        "desc": None,
        "checklists": [
            {"id": "b", "name": "Second", "pos": 2, "checkItems": None},
            {"id": "a", "name": "First", "pos": 1, "checkItems": [{"name": "do", "id": "c"}]},
        ],
    }
    comments = [
        {"id": "2" * 24, "data": {"text": "later"}, "date": "2026-02-01T00:00:00"},
        {"id": "1" * 24, "data": {"text": "sooner"}, "date": "bad", "memberCreator": {}},
        {"id": "x", "data": {"text": "no id"}},
        {"id": "3" * 24},
    ]
    text = normalizer.card_text(card, "B", "L", comments)
    assert text == normalizer.card_text(card, "B", "L", list(reversed(comments)))
    assert text.index("First") < text.index("Second") and "- [ ] do" in text
    assert text.index("sooner") < text.index("later") and "no id" not in text
    assert normalizer.title_of(card, "Card") == "Card"


def test_file_names() -> None:
    settings = config.parse_settings({})
    assert settings.mime_for("a.PDF") == "application/pdf"
    assert settings.mime_for(".pdf") is None and settings.mime_for("pdf") is None


def test_registration() -> None:
    assert REGISTRATION.source_field == "board_ids"
    assert REGISTRATION.sign_in is not None
    assert "scope=read&" in REGISTRATION.sign_in.instruction


def test_unreadable_address_is_refused() -> None:
    with pytest.raises(ConnectorContentError):
        client._host("https://trello.com:x/x")


def test_address_and_time_of_a_sparse_card() -> None:
    card = {"id": "0000000a" + "0" * 16, "url": "http://elsewhere.example.test"}
    assert normalizer._web_address(card) == f"https://trello.com/c/{card['id']}"
    assert normalizer.moment(None, card["id"]).timestamp() == 10


@pytest.mark.parametrize("change", [{"closed": True}, {"idBoard": SECRET}, {"idList": "gone"}])
async def test_card_that_left_during_a_pass(trello: Harness, change: dict[str, Any]) -> None:
    offer = trello.trello.restricts()
    card = trello.trello.cards[offer.removeprefix("card:")]
    row = {**card, **change}
    trello.hook = on(f"/1/cards/{card['id']}", httpx.Response(200, json=row))
    assert offer not in await trello.pass_()
