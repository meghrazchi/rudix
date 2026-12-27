"""Contentful: client, settings, rich text, linked entries, and bounds."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import uuid4

import httpx
import pytest

from app.domains.connectors.providers.contentful import client as client_module
from app.domains.connectors.providers.contentful import render as render_module
from app.domains.connectors.providers.contentful.client import (
    ContentfulClient,
    ContentfulRefusedError,
    ContentfulTooLargeError,
    contentful_client,
    file_url,
    query_value,
)
from app.domains.connectors.providers.contentful.config import (
    Account,
    parse_account,
    parse_settings,
    require_types,
)
from app.domains.connectors.providers.contentful.links import by_ids, read_linked
from app.domains.connectors.providers.contentful.normalizer import (
    Scope,
    asset_file,
    asset_item,
    entry_item,
)
from app.domains.connectors.providers.contentful.plugin import ADAPTER
from app.domains.connectors.providers.contentful.registration import REGISTRATION
from app.domains.connectors.providers.contentful.render import (
    Linked,
    Source,
    Writer,
    asset_title,
    links_of,
    title_of,
)
from app.domains.connectors.providers.contentful.schema import (
    ContentType,
    Schema,
    read_schema,
    read_types,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.connector_contract import setup_problems, shared_state

ACCOUNT = Account("space1", "master", "us", "placeholder-key")
TYPES = {
    "page": ContentType("page", "Page", "title", (("title", "Title"), ("body", "Body"))),
    "part": ContentType("part", "Part", "name", (("name", "Name"), ("next", "Next"))),
}
SCHEMA = Schema(TYPES, ("en-US", "de-DE"))
SOURCE = Source(SCHEMA, "")


def link(key: str, kind: str = "Entry") -> dict[str, Any]:
    return {"sys": {"type": "Link", "linkType": kind, "id": key}}


def entry(key: str, kind: str = "page", **fields: Any) -> dict[str, Any]:
    system = {"id": key, "contentType": link(kind, "ContentType"), "updatedAt": "2026-01-02T03:04Z"}
    return {"sys": system, "fields": fields}


def node(kind: str, *children: Any, **data: Any) -> dict[str, Any]:
    return {"nodeType": kind, "content": list(children), "data": data}


def text(value: str) -> dict[str, Any]:
    return {"nodeType": "text", "value": value}


# -- client ------------------------------------------------------------------------------


async def ask(answer: httpx.Response | Exception, account: Account = ACCOUNT) -> dict[str, Any]:
    def reply(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/spaces/space1/environments/master/entries"
        assert request.headers["authorization"] == "Bearer placeholder-key"
        assert "placeholder" not in str(request.url)
        if isinstance(answer, Exception):
            raise answer
        return answer

    async with contentful_client(account, httpx.MockTransport(reply)) as client:
        return await client.get("entries")


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401, json={}), ConnectorAuthError),
        (httpx.Response(403, json={}), ConnectorPermissionError),
        (httpx.Response(404, json={}), ConnectorPermissionError),
        (httpx.Response(400, json={"message": "Response size too big."}), ContentfulTooLargeError),
        (httpx.Response(400, json={"message": "Invalid"}), ContentfulRefusedError),
        (httpx.Response(422, json=[]), ContentfulRefusedError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), "unavailable"),
        (httpx.Response(408), "unavailable"),
        (httpx.Response(502, text="<html>"), "unavailable"),
        (httpx.Response(200, text="<html>"), "unavailable"),
        (httpx.Response(200, json=[]), "unavailable"),
        (httpx.ReadTimeout("simulated"), "unavailable"),
    ],
)
async def test_every_refusal_has_its_error(answer: Any, error: Any) -> None:
    expected = ConnectorProviderUnavailableError if error == "unavailable" else error
    with pytest.raises(expected) as caught:
        await ask(answer)
    assert type(caught.value) is expected
    assert "placeholder" not in str(caught.value) and "space1" not in str(caught.value)


@pytest.mark.parametrize(
    ("headers", "wait"),
    [
        ({"X-Contentful-RateLimit-Reset": "41"}, 41),
        ({"Retry-After": "7"}, 7),
        ({}, 2),
    ],
)
async def test_limits_say_how_long_to_wait(headers: dict[str, str], wait: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(httpx.Response(429, headers=headers, json={}))
    assert caught.value.retry_after_seconds == wait


async def test_eu_host_numbers_and_an_endless_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        return httpx.Response(200, content=b'{"n": 0.10000000000000000001}')

    eu = Account("space1", "master", "eu", "placeholder-key")
    async with contentful_client(eu, httpx.MockTransport(reply)) as client:
        assert await client.get("entries") == {"n": "0.10000000000000000001"}
    assert seen == ["cdn.eu.contentful.com"]
    monkeypatch.setattr(client_module, "MAX_ANSWER_BYTES", 5)
    with pytest.raises(ContentfulTooLargeError):
        await ask(httpx.Response(200, json={"items": []}))


@pytest.mark.parametrize(
    ("value", "region", "url"),
    [
        ("//assets.ctfassets.net/a/b.txt", "us", "https://assets.ctfassets.net/a/b.txt"),
        ("https://images.eu.ctfassets.net/a", "eu", "https://images.eu.ctfassets.net/a"),
        ("//assets.ctfassets.net/a", "eu", None),
        ("//assets.secure.ctfassets.net/a", "us", None),
        ("//assets.ctfassets.net.evil.test/a", "us", None),
        ("//user@assets.ctfassets.net/a", "us", None),
        ("//assets.ctfassets.net:8443/a", "us", None),
        ("http://assets.ctfassets.net/a", "us", None),
        ("//[broken", "us", None),
        (None, "us", None),
    ],
)
def test_files_come_from_listed_hosts_only(value: Any, region: str, url: str | None) -> None:
    assert file_url(value, region) == url


def test_only_one_parameter_is_taken_from_a_next_address() -> None:
    assert query_value("https://evil.test/x?pageNext=abc", "pageNext") == "abc"
    assert query_value("/x?other=1", "pageNext") is None
    assert query_value(None, "pageNext") is None
    assert query_value("https://[broken", "pageNext") is None


@pytest.mark.parametrize(
    ("answer", "result"),
    [
        (httpx.Response(200, content=b"abc"), b"abc"),
        (httpx.Response(200, content=b"abcdef"), None),
        (httpx.Response(429), ConnectorProviderUnavailableError),
        (httpx.Response(503), ConnectorProviderUnavailableError),
        (httpx.Response(302, headers={"location": "https://evil.test"}), ConnectorContentError),
        (httpx.ConnectError("simulated"), ConnectorProviderUnavailableError),
    ],
)
async def test_download(answer: Any, result: Any) -> None:
    def reply(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        if isinstance(answer, Exception):
            raise answer
        return answer

    async with httpx.AsyncClient(transport=httpx.MockTransport(reply)) as http:
        client = ContentfulClient(http, ACCOUNT)
        url = "https://assets.ctfassets.net/a"
        if isinstance(result, type):
            with pytest.raises(result):
                await client.download(url, 5)
        else:
            assert await client.download(url, 5) == result
        with pytest.raises(ConnectorContentError, match="unexpected address"):
            await client.download("https://evil.test/a", 5)


# -- settings ----------------------------------------------------------------------------


def signed_in(**changed: Any) -> dict[str, Any]:
    fields = {
        "space_id": "space1",
        "environment_id": "master",
        "region": "us",
        "access_token": "placeholder-key",
        **changed,
    }
    return {"service_account_json": fields}


@pytest.mark.parametrize(
    "credential",
    [
        {},
        {"service_account_json": "text"},
        signed_in(space_id="a/b"),
        signed_in(environment_id=".."),
        signed_in(region="evil.test"),
        signed_in(access_token="short"),
    ],
)
def test_a_bad_sign_in_is_refused(credential: dict[str, Any]) -> None:
    with pytest.raises(ConnectorAuthError):
        parse_account(credential)


@pytest.mark.parametrize(
    "bad",
    [
        {"content_type_ids": "page"},
        {"content_type_ids": ["a,b"]},
        {"content_type_ids": [str(number) for number in range(101)]},
        {"locale": "de_DE!"},
        {"file_types": ["exe"]},
        {"file_types": "pdf"},
        {"max_file_size_mb": 101},
        {"max_file_size_mb": "5"},
        {"link_depth": 4},
        {"link_depth": "1"},
    ],
)
def test_a_bad_setting_fails_the_run(bad: dict[str, Any]) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_settings(bad)


def test_defaults_and_fingerprint() -> None:
    settings = parse_settings({})
    assert (settings.locale, settings.link_depth, settings.include_assets) == ("", 1, False)
    assert not settings.open_to_all
    assert parse_settings({"open_to_all_members": "true"}).open_to_all is False
    assert parse_settings({"link_depth": 0}).link_depth == 0
    assert parse_settings({}, source_id="page").content_types == ("page",)
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        require_types(settings)
    opened = parse_settings({"open_to_all_members": True})
    assert settings.fingerprint(ACCOUNT) != opened.fingerprint(ACCOUNT)
    other = Account("space1", "staging", "us", "placeholder-key")
    assert settings.fingerprint(ACCOUNT) != settings.fingerprint(other)
    renewed = Account("space1", "master", "us", "another-placeholder")
    assert settings.fingerprint(ACCOUNT) == settings.fingerprint(renewed)


def test_registration_and_memory() -> None:
    assert REGISTRATION.config_schema["required"] == ["content_type_ids"]
    assert not setup_problems(REGISTRATION, ADAPTER)
    assert not shared_state(ADAPTER)


# -- text ----------------------------------------------------------------------------------


def test_rich_text_is_readable() -> None:
    body = node(
        "document",
        node("heading-2", text("Rules")),
        node("heading-3"),
        node(
            "paragraph",
            text("See "),
            node("hyperlink", text("here"), uri="https://example.test"),
            node("hyperlink", text("https://x.test"), uri="https://x.test"),
            node("entry-hyperlink", text(" there"), target=link("a")),
        ),
        node("unordered-list", node("list-item", node("paragraph", text("one")))),
        node("ordered-list", node("list-item", node("paragraph", text("two")))),
        node("blockquote", node("paragraph", text("said"))),
        node("hr"),
        node(
            "table",
            node(
                "table-row",
                node("table-cell", node("paragraph", text("a"))),
                node("table-header-cell", node("paragraph", text("b"))),
            ),
        ),
        node("embedded-asset-block", target=link("file", "Asset")),
        node("embedded-asset-block", target=link("unknown", "Asset")),
        node("embedded-resource-block", target={"sys": "odd"}),
        node("embedded-entry-block", target="odd"),
        "not a node",
    )
    linked = Linked(assets={"file": {"fields": {"title": "Plan"}}})
    written = Writer(SOURCE, linked).document(entry("p", title="Handbook", body=body))
    assert written == (
        "Handbook\n\nContent type: Page\n\n"
        "Title: Handbook\nBody:\n## Rules\n\n"
        "See here (https://example.test)https://x.test there\n\n"
        "- one\n\n1. two\n\n> said\n\n---\n\na | b\n\n[File: Plan]\n"
    )


def test_values_of_every_kind() -> None:
    deep: Any = "x"
    for _ in range(60):
        deep = [deep]
    nested: Any = text("x")
    for _ in range(60):
        nested = node("paragraph", nested)
    written = Writer(SOURCE, Linked()).document(
        entry(
            "p",
            flag=True,
            off=False,
            count=12345678901234567890,
            price="1.50",
            where={"lat": "1.5", "lon": "2.5"},
            tags=["a", "b"],
            meta={"sys": {"type": "own"}, "b": 1},
            picture="![a chart](//images.ctfassets.net/x.png) here",
            notes="![" * 20_000,
            nothing=None,
            deep=deep,
            nested=node("document", nested),
        )
    )
    for line in (
        "flag: yes",
        "off: no",
        "count: 12345678901234567890",
        "price: 1.50",
        "where: 1.5, 2.5",
        "tags: a, b",
        'meta: {"b": 1, "sys": {"type": "own"}}',
        "picture: a chart here",
    ):
        assert line in written
    assert "nothing" not in written and "deep" not in written


def test_a_value_too_deep_for_json_is_left_out() -> None:
    endless: dict[str, Any] = {}
    value = endless
    for _ in range(100_000):
        value["a"] = {}
        value = value["a"]
    assert "odd" not in Writer(SOURCE, Linked()).document(entry("p", odd=endless))


def test_only_links_to_entries_and_assets_count() -> None:
    deep: Any = link("far")
    for _ in range(60):
        deep = [deep]
    one = entry("p", a=link("x", "Space"), b=link(""), c=deep, d=[link("y")])
    assert links_of(one, SOURCE) == [("Entry", "y")]


def test_a_very_long_text_is_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render_module, "MAX_TEXT_CHARS", 10)
    assert Writer(SOURCE, Linked()).document(entry("p", title="x" * 50)).endswith("[truncated]\n")


def test_languages() -> None:
    source = Source(SCHEMA, "*")
    one = entry(
        "p",
        title={"de-DE": "Haus", "en-US": "House"},
        body={"de-DE": "nur deutsch"},
        extra={"fr-FR": "maison", "en-US": "home"},
        broken="no languages",
    )
    written = Writer(source, Linked()).document(one)
    assert written.startswith("House\n")
    assert "Title (en-US): House\nTitle (de-DE): Haus\nBody: nur deutsch" in written
    assert "extra (en-US): home\nextra (fr-FR): maison" in written
    assert "broken" not in written
    assert title_of(entry("p", title={"de-DE": " "}), source) == "Page p"
    assert title_of(entry("q", "unknown"), source) == "Entry q"
    assert not links_of({"sys": {}, "fields": []}, source)


def test_a_loop_of_entries_ends() -> None:
    first = entry("a", "part", name="A", next=link("b"))
    second = entry("b", "part", name="B", next=[link("a"), link("b")])
    linked = Linked(entries={"a": first, "b": second}, depth=3)
    written = Writer(SOURCE, linked).document(first)
    assert written.count("Name: B") == 1 and written.count("Name: A") == 1
    shallow = Writer(SOURCE, Linked(entries={"b": second}, depth=0)).document(first)
    assert "Next: B" in shallow and "Name: B" not in shallow


# -- linked entries --------------------------------------------------------------------------


class Store:
    """``sys.id[in]`` queries over entries and assets."""

    def __init__(self, *rows: dict[str, Any], refuse: Callable[[list[str]], bool] | None = None):
        self.rows = {row["sys"]["id"]: row for row in rows}
        self.refuse = refuse
        self.asked: list[list[str]] = []

    async def get(self, path: str, query: dict[str, str]) -> dict[str, Any]:
        ids = query["sys.id[in]"].split(",")
        self.asked.append(ids)
        if self.refuse and self.refuse(ids):
            raise ContentfulTooLargeError("too large")
        return {"items": [self.rows[key] for key in ids if key in self.rows]}


async def test_links_are_read_to_the_chosen_depth() -> None:
    parts = [entry(f"e{n}", "part", name=f"N{n}", next=link(f"e{n + 1}")) for n in range(1, 6)]
    store: Any = Store(*parts, {"sys": {"id": "f"}, "fields": {"title": "F"}})
    root = entry(
        "e0",
        "part",
        next=[link("e1"), link("e0"), link("bad,id"), link("f", "Asset"), link("gone")],
    )
    (nothing,) = await read_linked(store, [root], SOURCE, 0)
    assert not nothing.entries and not store.asked
    (found,) = await read_linked(store, [root], SOURCE, 2)
    assert set(found.entries) == {"e1", "e2", "e3"}
    assert set(found.assets) == {"f"}
    assert all("bad,id" not in asked for asked in store.asked)


async def test_links_per_document_are_bounded() -> None:
    many = [entry(f"m{n}", "part", name="x") for n in range(80)]
    store: Any = Store(*many)
    root = entry("r", "part", next=[link(f"m{n}") for n in range(80)])
    other = entry("s", "part", next=[link("m1"), link("m1")])
    first, second = await read_linked(store, [root, other], SOURCE, 1)
    assert len(first.entries) == 50 and set(second.entries) == {"m1"}


async def test_an_entry_is_asked_for_once() -> None:
    parts = [entry("a", "part", name="A"), entry("b", "part", next=link("a"))]
    store: Any = Store(*parts)
    roots = [entry("r", "part", next=link("a")), entry("s", "part", next=link("b"))]
    _, second = await read_linked(store, roots, SOURCE, 1)
    assert set(second.entries) == {"a", "b"}
    assert sorted(key for asked in store.asked for key in asked) == ["a", "b"]


async def test_a_refused_part_is_split() -> None:
    rows = [entry("a"), entry("b"), entry("c")]
    store: Any = Store(*rows, refuse=lambda ids: "b" in ids)
    assert set(await by_ids(store, "entries", ["a", "b", "c"], {})) == {"a", "c"}
    assert await by_ids(store, "entries", [], {}) == {}


# -- items -----------------------------------------------------------------------------------


def test_items() -> None:
    scope = Scope(uuid4(), uuid4())
    closed = parse_settings({})
    made = entry_item(entry("p", title="T" * 2000), SOURCE, Linked(), scope, ACCOUNT, closed)
    assert made.access == ItemAccess.unknown()
    assert len(made.title) == 1024
    assert made.source_url == (
        "https://app.contentful.com/spaces/space1/environments/master/entries/p"
    )
    assert made.updated_at.year == 2026
    opened = parse_settings({"open_to_all_members": True})
    file = {"fileName": "a/b.pdf", "url": "//assets.ctfassets.net/x", "details": "odd"}
    asset = {"sys": {"id": "f", "updatedAt": "2026-01-01T00:00:00"}, "fields": {"file": file}}
    taken = asset_file(asset, ACCOUNT, opened)
    assert taken is not None and taken.name == "a_b.pdf" and taken.size == 0
    item = asset_item(asset, taken, scope, ACCOUNT, opened)
    assert item.access == ItemAccess.public() and item.title == "a/b.pdf"
    assert item.updated_at.tzinfo is not None
    undated = entry_item({"sys": {"id": "u"}}, SOURCE, Linked(), scope, ACCOUNT, closed)
    assert undated.updated_at.year == 1970
    assert asset_file({"fields": "odd"}, ACCOUNT, opened) is None
    assert asset_file({}, ACCOUNT, opened) is None
    assert asset_file({"fields": {}}, ACCOUNT, opened) is None
    odd_date = entry_item(
        {"sys": {"id": "u", "updatedAt": "soon"}}, SOURCE, Linked(), scope, ACCOUNT, closed
    )
    assert odd_date.updated_at.year == 1970
    assert asset_title({"fields": "odd"}) == ""


# -- content model ---------------------------------------------------------------------------


class Model:
    def __init__(self, types: list[dict[str, Any]]) -> None:
        self.types = types

    async def get(self, path: str, query: dict[str, str] | None = None) -> dict[str, Any]:
        if path == "locales":
            return {"items": [{"code": "de"}, {"code": "en", "default": True}, {}]}
        skip = int((query or {})["skip"])
        return {"items": self.types[skip : skip + 1000]}


async def test_the_content_model_is_read_in_pages() -> None:
    rows = [{"sys": {"id": f"t{n}"}, "fields": [{"id": "f"}, "odd"]} for n in range(1001)]
    model: Any = Model([*rows, {"name": "no id"}])
    schema = await read_schema(model)
    assert len(schema.types) == 1001 and schema.locales == ("en", "de")
    assert schema.types["t0"].fields == (("f", "f"),)
    assert schema.digest() != SCHEMA.digest()
    endless: Any = Model(rows[:1000] * 6)
    with pytest.raises(ConnectorProviderUnavailableError, match="more content types"):
        await read_types(endless)
    broken: Any = Model(None)  # type: ignore[arg-type]
    broken.get = lambda *_: _answer({})
    with pytest.raises(ConnectorProviderUnavailableError, match="no list"):
        await read_types(broken)


async def _answer(value: dict[str, Any]) -> dict[str, Any]:
    return value
