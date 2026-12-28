"""Figma: settings, sign-in errors, reading order, documents, and choosing teams."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.figma import client as client_module
from app.domains.connectors.providers.figma import documents
from app.domains.connectors.providers.figma.client import FigmaClient
from app.domains.connectors.providers.figma.config import parse_config, team_of_link
from app.domains.connectors.providers.figma.discovery import HINT
from app.domains.connectors.providers.figma.layers import page_text
from app.domains.connectors.providers.figma.registration import REGISTRATION
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.sdk.testing import run_adapter_contract_suite
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_figma_fake import (
    CONN,
    ORG,
    FakeFigma,
    comment,
    credential,
    layer,
    pass_over,
    words,
)


@pytest.fixture
def figma() -> FakeFigma:
    fake = FakeFigma()
    fake.folders = {"10": "", "11": "10", "20": ""}
    fake.add_file("A", "10")
    fake.add_file("B", "10")
    fake.add_file("C", "11")
    fake.comments["A"] = [comment("1", "Why blue?")]
    return fake


def _error(status: int, **headers: str) -> httpx.Response:
    names = {name.replace("_", "-"): value for name, value in headers.items()}
    return httpx.Response(status, headers=names, json={"status": status, "err": "simulated"})


async def _text(fake: FakeFigma, item: str) -> str:
    found = await fake.adapter().download_file_content(
        provider_item_id=item, mime_type="text/plain", decrypted_credential=credential()
    )
    assert found is not None
    return found[0].decode()


# -- settings ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("link", "team"),
    [
        ("https://www.figma.com/files/181/team/153/Design", "153"),
        ("https://www.figma.com/files/team/153/Design?fuid=1", "153"),
        ("https://figma.com/files/181/team/153", "153"),
        ("http://www.figma.com/files/team/153", None),
        ("https://www.figma.com.example.test/files/team/153", None),
        ("https://user@www.figma.com/files/team/153", None),
        ("https://www.figma.com/file/abc", None),
        ("https://[bad", None),
        ("", None),
    ],
)
def test_team_link(link: str, team: str | None) -> None:
    assert team_of_link(link) == team


def test_settings() -> None:
    chosen = ["folder:1/20", "https://www.figma.com/files/team/1/Design", "team:1"]
    config = parse_config({"sources": chosen}, None)
    assert [source.key for source in config.sources] == ["team:1", "folder:1/20"]
    assert config.include_comments
    assert [s.key for s in parse_config({"sources": chosen}, "team:9").sources] == ["team:9"]
    changed = parse_config({"sources": chosen, "include_comments": False}, None)
    assert changed.fingerprint() != config.fingerprint()


@pytest.mark.parametrize(
    ("settings", "said"),
    [
        ({}, "Choose at least one"),
        ({"sources": "team:1"}, "must be a list"),
        ({"sources": ["team:../../v1/me"]}, "is not valid"),
        ({"sources": ["folder:1/2?x=1"]}, "is not valid"),
        ({"sources": [f"team:{n}" for n in range(51)]}, "at most 50"),
        ({"sources": ["team:1"], "include_comments": "yes"}, "on or off"),
    ],
)
def test_wrong_settings_are_named(settings: dict[str, Any], said: str) -> None:
    with pytest.raises(ConnectorContentError, match=said):
        parse_config(settings, None)


def test_registration_only_reads() -> None:
    assert REGISTRATION.oauth is not None
    assert all(scope.endswith(":read") for scope in REGISTRATION.oauth.default_scopes)
    assert set(REGISTRATION.config_schema["properties"]) == {"sources", "include_comments"}


# -- calls ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ConnectorContentError),
        (401, ConnectorAuthError),
        (404, ConnectorContentError),
        (418, ConnectorContentError),
        (302, ConnectorProviderUnavailableError),
        (408, ConnectorProviderUnavailableError),
        (503, ConnectorProviderUnavailableError),
        (429, ConnectorRateLimitError),
    ],
)
async def test_status_codes(figma: FakeFigma, status: int, error: type[Exception]) -> None:
    figma.fail["/v1/x"] = _error(
        status, location="https://elsewhere.example.test/", retry_after="7"
    )
    async with FigmaClient("placeholder-token", transport=httpx.MockTransport(figma.handle)) as api:
        with pytest.raises(error) as raised:
            await api.get("/v1/x")
    assert len(figma.requests) == 1, "a redirect is not followed"
    if isinstance(raised.value, ConnectorRateLimitError):
        assert raised.value.retry_after_seconds == 7
        assert "Dev or Full" not in str(raised.value)


async def test_a_small_seat_is_named(figma: FakeFigma) -> None:
    figma.fail["/v2/teams/1/folders"] = _error(
        429, retry_after="400000", x_figma_rate_limit_type="low"
    )
    with pytest.raises(ConnectorRateLimitError, match="Dev or Full seat") as raised:
        await pass_over(figma.adapter(), credential())
    assert raised.value.retry_after_seconds == 400_000


async def test_403_is_a_lost_sign_in_or_a_missing_permission(figma: FakeFigma) -> None:
    figma.fail["/v1/files/A"] = _error(403)
    with pytest.raises(ConnectorPermissionError):
        await _text(figma, "file:A")
    figma.fail["/v1/me"] = _error(403)
    with pytest.raises(ConnectorAuthError):
        await _text(figma, "file:A")
    figma.fail["/v1/me"] = _error(503)
    with pytest.raises(ConnectorPermissionError):
        await _text(figma, "file:A")


async def test_no_token_no_call(figma: FakeFigma) -> None:
    with pytest.raises(ConnectorAuthError):
        await pass_over(figma.adapter(), credential(access_token=None))
    assert figma.requests == []


async def test_network_error_and_bad_answers(figma: FakeFigma) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("simulated", request=request)

    for reply in (
        refuse,
        httpx.Response(200, content=b"<html>"),
        httpx.Response(200, json=[]),
        httpx.Response(200, json={"name": "no list"}),
        httpx.Response(200, json={"folders": ["10"]}),
        httpx.Response(200, json={"folders": [{"name": "no id"}]}),
    ):
        figma.fail["/v2/teams/1/folders"] = reply
        with pytest.raises(ConnectorProviderUnavailableError):
            await pass_over(figma.adapter(), credential())


async def test_answers_have_a_limit(figma: FakeFigma) -> None:
    api = FigmaClient("placeholder-token", transport=httpx.MockTransport(figma.handle))
    with pytest.raises(ConnectorContentError, match="too large"):
        await api.read("/v1/me", max_bytes=5)
    deep = b'{"a":' * 200_000 + b"1" + b"}" * 200_000
    with pytest.raises(ConnectorContentError, match="nested too deeply"):
        client_module.decode(deep)


# -- text ------------------------------------------------------------------------------------


def _lines(page: dict[str, Any], limit: int = 10_000) -> list[str]:
    return [line for line in page_text(page, limit=limit).split("\n") if line]


def test_reading_order_is_by_rows_not_by_depth() -> None:
    page = layer(
        "CANVAS",
        "Home",
        words("below", 0, 100),
        words("right", 50, 2),
        words("left", 0, 5),
        {"type": "TEXT", "characters": "without a place"},
        words("no height", 0, 200, absoluteBoundingBox={"x": 0, "y": 1}),
        "not a layer",  # type: ignore[arg-type]
    )
    assert _lines(page) == ["# Home", "left", "right", "below", "without a place", "no height"]


def test_ordered_layers_keep_their_order() -> None:
    row = layer("FRAME", "Row", words("one", 9), words("two", 0), layoutMode="HORIZONTAL")
    cells = [
        {"type": "TABLE_CELL", "characters": text, "absoluteBoundingBox": None}
        for text in ("a", "b")
    ]
    assert _lines(layer("CANVAS", "", row, layer("TABLE", "T", *cells))) == [
        *("# Page", "## Row", "one", "two", "a", "b")
    ]


def test_names_hidden_layers_and_copies() -> None:
    section = layer(
        "SECTION",
        "Ideas",
        layer("FRAME", "Card", layer("FRAME", "Frame 27", words("inside"))),
        {"type": "STICKY", "name": "Sticky", "characters": "note"},
    )
    page = layer(
        "CANVAS",
        "Board",
        section,
        layer("FRAME", "Old", words("secret"), visible=False),
        layer("GROUP", "Group 5", words("same", 0, 1), words("same", 0, 90)),
        layer("COMPONENT", "Button"),
    )
    assert _lines(page) == [
        *("# Board", "## Ideas", "## Card", "inside", "note", "same", "## Button")
    ]


def test_deep_and_long_pages() -> None:
    node = words("bottom")
    for _ in range(5000):
        node = layer("GROUP", "", node)
    assert _lines(layer("CANVAS", "Deep", node)) == ["# Deep", "bottom"]
    page = layer("CANVAS", "Long", words("first"), words("x" * 50, 0, 50))
    assert _lines(page, 30) == ["# Long", "first", "(This page holds more text than can be read.)"]


# -- documents ---------------------------------------------------------------------------------


async def test_file_document(figma: FakeFigma) -> None:
    figma.pages["A"] = [layer("CANVAS", "Start", words("Hi \ud800\x00there")), layer("CANVAS", "2")]
    whole = figma._file("A", [], httpx.QueryParams())
    figma.fail["/v1/files/A"] = httpx.Response(200, content=json.dumps(whole).encode())
    text = await _text(figma, "file:A")
    assert (
        text
        == "File A\n\nType: Figma design\n\n# Start\nHi \N{REPLACEMENT CHARACTER}there\n\n# 2\n"
    )
    assert await _text(figma, "file:A") == text
    assert figma.asked("/v1/files/A") == 2, "one call per read"


async def test_large_file_is_read_page_by_page(
    figma: FakeFigma, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A limit after the first page: the next try goes on with the second one."""
    figma.pages["A"] = [layer("CANVAS", name, words(f"text {name}")) for name in "123"]
    limited = [True]

    def reply(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/nodes"):
            page = request.url.params["ids"]
            if page == "CANVAS:2" and limited:
                limited.pop()
                return _error(429, retry_after="30")
            if page == "CANVAS:3":
                return _error(400)
        elif "depth" not in request.url.params:
            return _error(400)
        del figma.fail[request.url.path]
        try:
            return figma.handle(request)
        finally:
            figma.fail[request.url.path] = reply

    figma.fail = {"/v1/files/A": reply, "/v1/files/A/nodes": reply}
    adapter, cred = figma.adapter(), credential()

    async def read(cred: dict[str, Any]) -> str:
        found = await adapter.download_file_content(
            provider_item_id="file:A", mime_type=None, decrypted_credential=cred
        )
        assert found is not None
        return found[0].decode()

    with pytest.raises(ConnectorRateLimitError):
        await read(cred)
    figma.requests.clear()
    text = await read(cred)
    assert "# 1\ntext 1" in text and "# 2\ntext 2" in text
    assert "# 3\n(This page is too large to be read.)" in text
    assert figma.asked("ids=CANVAS%3A1") == 0, "page one was read before the limit"
    figma.requests.clear()
    assert await read({**cred, "connection_scope": "another"}) == text
    assert figma.asked("ids=CANVAS%3A1") > 0, "another connection reads for itself"

    monkeypatch.setattr(documents, "MAX_PAGES", 2)
    assert "more pages than can be read" in await read(cred)


async def test_large_file_without_version_or_page(figma: FakeFigma) -> None:
    outline = {"name": "A", "document": {"children": [{"id": "1:1", "name": "Gone"}]}}

    def reply(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=outline) if request.url.params else _error(400)

    figma.fail["/v1/files/A"] = reply
    assert await _text(figma, "file:A") == "A\n\n# Gone\n"
    figma.fail["/v1/files/A/nodes"] = httpx.Response(200, json={"nodes": []})
    assert await _text(figma, "file:A") == "A\n\n# Gone\n"


async def test_document_limits(figma: FakeFigma, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(documents, "MAX_FILE_TEXT", 12)
    text = await _text(figma, "file:A")
    assert "# Start\nhell\n" in text and "more text than can be read" in text
    figma.fail["/v1/files/A"] = httpx.Response(200, json={"name": "A"})
    with pytest.raises(ConnectorProviderUnavailableError):
        await _text(figma, "file:A")


async def test_comments_document(figma: FakeFigma) -> None:
    figma.comments["A"] = [
        comment("3", "Later", created_at="2026-05-02T10:00:00+02:00", user=None, order_id=None),
        comment("2", "Yes", parent_id="1", order_id=None),
        comment("1", "Why blue?"),
        comment("4", "  "),
    ]
    text = await _text(figma, "comments:A")
    assert text == (
        "Comments on File A\n\n"
        "Ana, comment 1 (2026-05-01 10:00 UTC):\nWhy blue?\n\n"
        "Ana, reply to comment 1 (2026-05-01 10:00 UTC):\nYes\n\n"
        "Someone, comment (2026-05-02 08:00 UTC):\nLater\n"
    )
    figma.comments["A"].reverse()
    assert await _text(figma, "comments:A") == text, "the order of the answer does not matter"
    figma.fail["/v1/files/A/meta"] = httpx.Response(200, json={})
    assert (await _text(figma, "comments:A")).startswith("Comments on Figma file\n")


@pytest.mark.parametrize("item", ["folder:10", "file:../me", "comments:B", "file:"])
async def test_nothing_to_download(figma: FakeFigma, item: str) -> None:
    found = await figma.adapter().download_file_content(
        provider_item_id=item, mime_type=None, decrypted_credential=credential()
    )
    assert found is None


# -- choosing ------------------------------------------------------------------------------------


async def _choices(fake: FakeFigma, query: str | None, **settings: Any) -> list[Any]:
    page = await fake.adapter().discover_sources(
        decrypted_credential=credential(**settings), query=query
    )
    assert page.next_cursor is None
    return page.sources


async def test_team_link_lists_its_folders(figma: FakeFigma) -> None:
    link = "https://www.figma.com/files/5/team/1/Design"
    found = await _choices(figma, link, sources=[])
    assert [(s.provider_source_id, s.name) for s in found] == [
        ("team:1", "Design (whole team)"),
        ("folder:1/10", "Folder 10"),
        ("folder:1/20", "Folder 20"),
    ]
    # What was chosen before is listed without the link, and can be searched.
    again = await _choices(figma, None, sources=["folder:1/20"])
    assert [s.name for s in again] == [s.name for s in found]
    assert [s.name for s in await _choices(figma, "folder 2")] == ["Folder 20"]


async def test_without_a_team_the_list_says_what_to_do(figma: FakeFigma) -> None:
    (hint,) = await _choices(figma, "design", sources=None)
    assert hint.name == HINT and hint.metadata == {"selectable": False}
    assert figma.requests == []


async def test_foreign_team_and_unnamed_folders(figma: FakeFigma) -> None:
    with pytest.raises(ConnectorPermissionError, match="cannot open that team"):
        await _choices(figma, "https://www.figma.com/files/team/2")
    figma.fail["/v2/teams/1/folders"] = httpx.Response(200, json={"folders": [{"id": "5"}, {}]})
    assert [s.name for s in await _choices(figma, None)] == ["Team 1 (whole team)", "Folder 5"]


# -- contract ------------------------------------------------------------------------------------


async def test_contract_and_closed_access(figma: FakeFigma) -> None:
    await run_adapter_contract_suite(
        figma.adapter(), organization_id=ORG, connection_id=CONN, credential=credential()
    )
    items, _ = await pass_over(figma.adapter(), credential())
    assert len(items) == 3 + 3 + 1
    assert {item.access for item in items} == {ItemAccess.unknown()}
    assert {item.visibility.value for item in items} == {"restricted"}
