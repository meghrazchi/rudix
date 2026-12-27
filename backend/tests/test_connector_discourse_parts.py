"""Discourse: addresses and settings, the HTTP layer, access rules and the text of a topic."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
import pytest

from app.core import egress_guard
from app.domains.connectors.providers.discourse import client as client_module
from app.domains.connectors.providers.discourse import topics as topics_module
from app.domains.connectors.providers.discourse.access import category_access
from app.domains.connectors.providers.discourse.client import (
    DiscourseNotFoundError,
    discourse_client,
)
from app.domains.connectors.providers.discourse.config import (
    Account,
    parse_account,
    parse_settings,
)
from app.domains.connectors.providers.discourse.normalizer import (
    html_to_text,
    is_shown,
    tag_names,
    timestamp,
    topic_text,
)
from app.domains.connectors.providers.discourse.topics import open_topic, read_posts
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

KEY = "placeholder" * 4
ACCOUNT = Account("forum.example.test", "/community", "admin", KEY)


def credential(address: str = "https://forum.example.com", **more: Any) -> dict[str, Any]:
    values = {"address": address, "api_username": "admin", "api_key": KEY, **more}
    return {"service_account_json": values}


@pytest.fixture(autouse=True)
def public_dns(monkeypatch: pytest.MonkeyPatch) -> None:
    async def resolve(host: str, port: int) -> list[str]:
        if host.startswith("unknown"):
            raise OSError("no such host")
        if host.startswith("private"):
            return ["10.0.0.1"]
        return ["2606:2800:220:1::1" if host.startswith("six") else "93.184.216.34"]

    monkeypatch.setattr(egress_guard, "_resolver", resolve)


@pytest.mark.parametrize(
    ("address", "root"),
    [
        ("https://Forum.Example.com/", "https://forum.example.com"),
        ("https://example.com/community/", "https://example.com/community"),
        ("https://93.184.216.34", "https://93.184.216.34"),
    ],
)
def test_addresses(address: str, root: str) -> None:
    assert parse_account(credential(address)).web_root == root


@pytest.mark.parametrize(
    "address",
    [
        "",
        "http://forum.example.com",
        "https://forum.example.com:8443",
        "https://user@forum.example.com",
        "https://forum.example.com?a=1",
        "https://forum.example.com/a/../b",
        "https://forum",
        "https://10.0.0.1",
        "https://127.0.0.1",
        "https://[::1]",
        "https://forum.example.com:x",
    ],
)
def test_refused_addresses(address: str) -> None:
    with pytest.raises(ConnectorPermissionError):
        parse_account(credential(address))


@pytest.mark.parametrize(
    "given",
    [{"api_key": "short"}, {"api_username": "a b"}, {"api_key": ""}],
)
def test_refused_keys(given: dict[str, str]) -> None:
    with pytest.raises(ConnectorAuthError):
        parse_account(credential(**given))
    with pytest.raises(ConnectorAuthError):
        parse_account({})


def test_the_key_is_not_shown_and_the_site_names_the_forum() -> None:
    account = parse_account(credential())
    assert KEY not in repr(account)
    assert account.site != parse_account(credential("https://other.example.com")).site


def test_settings() -> None:
    chosen = parse_settings({**credential(), "category_ids": ["12", "3", "3"]})
    assert chosen.categories == (3, 12)
    assert parse_settings(credential(), "7").categories == (7,)
    for bad in ([], "5", [5], ["0"], [str(n) for n in range(1, 102)]):
        with pytest.raises(ConnectorPermissionError):
            parse_settings({**credential(), "category_ids": bad})


@pytest.mark.parametrize(
    ("row", "anonymous", "mode", "readers"),
    [
        ({}, True, ItemAccessMode.unknown, []),
        ({"read_restricted": False}, True, ItemAccessMode.public_in_source, []),
        ({"read_restricted": False}, False, ItemAccessMode.restricted, ["members:s"]),
        ({"read_restricted": True}, False, ItemAccessMode.unknown, []),
        (
            {
                "read_restricted": True,
                "group_permissions": [
                    {"group_id": 0, "permission_type": 3},
                    {"group_id": 5, "permission_type": 1},
                    {"group_id": 4, "permission_type": 1},
                    {"group_id": 14, "permission_type": 2},
                    {"group_id": 50, "permission_type": 9},
                    {"group_id": "51", "permission_type": 1},
                    {"group_id": -1, "permission_type": 1},
                    "junk",
                ],
            },
            False,
            ItemAccessMode.restricted,
            ["group:s:14", "members:s"],
        ),
    ],
)
def test_access(
    row: dict[str, Any], anonymous: bool, mode: ItemAccessMode, readers: list[str]
) -> None:
    access = category_access("s", row, anonymous=anonymous)
    assert access.mode is mode
    assert [reader.provider_id for reader in access.readers] == readers


def test_text_of_a_post() -> None:
    html = (
        "<p><span>One</span>   two</p><p></p><p>three<img alt=':smile:'></p><script>no()</script>"
        "<style>x</style><table><tr><td>a</td><td>b</td></tr></table><pre>  x = 1\n  y</pre>"
    )
    assert html_to_text(html) == "One two\n\nthree:smile:\n\na b\n  x = 1\n  y"
    assert html_to_text(" " * 90_000 + "\n" * 90_000 + "end") == "end"


def test_only_what_every_reader_sees_is_shown() -> None:
    post = {"id": 1, "post_type": 1, "hidden": False, "deleted_at": None}
    assert is_shown(post) and is_shown({**post, "post_type": 2})
    for change in (
        {"post_type": 3},
        {"post_type": 4},
        {"hidden": True},
        {"hidden": None},
        {"deleted_at": "2026-01-01"},
        {"user_deleted": True},
        {"id": "1"},
    ):
        assert not is_shown({**post, **change})
    assert not is_shown("post")
    assert not is_shown({k: v for k, v in post.items() if k != "hidden"})


def test_topic_text_is_stable_and_clipped(monkeypatch: pytest.MonkeyPatch) -> None:
    posts = [
        {"id": 2, "post_number": 2, "username": "b", "cooked": "second"},
        {"id": 1, "post_number": "1", "cooked": "first"},
    ]
    topic = {"tags": [{"name": "z"}, "a"]}
    text = topic_text(topic, 9, "General", posts, truncated=False)
    assert text == topic_text(topic, 9, "General", list(reversed(posts)), truncated=False)
    assert text.startswith("Topic 9\n\nType: Topic\nCategory: General\nTags: a, z")
    assert "Unknown user" in text and text.index("first") < text.index("second")
    assert topic_text(topic, 9, "General", posts, truncated=True).endswith("[truncated]\n")
    monkeypatch.setattr("app.domains.connectors.providers.discourse.normalizer.MAX_TEXT_CHARS", 10)
    assert topic_text(topic, 9, "General", posts, truncated=False).endswith("[truncated]\n")
    assert tag_names({"tags": "x"}) == ""
    assert timestamp("2026-01-01T00:00:00").tzinfo is not None
    assert timestamp(None).year == 1970


async def ask(handler: Any, path: str = "/x.json") -> Any:
    async with discourse_client(ACCOUNT, httpx.MockTransport(handler)) as client:
        return await client.get(path)


async def test_requests_go_to_the_checked_address_under_the_folder() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={}, headers={"set-cookie": "_t=abc; Path=/"})

    async with discourse_client(ACCOUNT, httpx.MockTransport(handler)) as client:
        await client.get("/x.json")
        await client.get("/x.json", anonymous=True)
    signed, visitor = seen
    assert str(signed.url) == "https://93.184.216.34/community/x.json"
    assert signed.headers["host"] == "forum.example.test"
    assert signed.extensions["sni_hostname"] == "forum.example.test"
    assert signed.headers["api-key"] == KEY and signed.headers["api-username"] == "admin"
    assert "api-key" not in visitor.headers and "cookie" not in visitor.headers


async def test_an_address_in_six() -> None:
    account = Account("six.example.test", "", "admin", KEY)

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "2606:2800:220:1::1"
        return httpx.Response(200, json={})

    async with discourse_client(account, httpx.MockTransport(handler)) as client:
        assert await client.get("/x.json") == {}


@pytest.mark.parametrize(
    ("host", "error"),
    [
        ("private.example.test", ConnectorPermissionError),
        ("unknown.example.test", ConnectorProviderUnavailableError),
    ],
)
async def test_hosts_that_are_not_asked(host: str, error: type[Exception]) -> None:
    account = Account(host, "", "admin", KEY)
    with pytest.raises(error):
        async with discourse_client(account) as client:
            await client.get("/x.json")


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, DiscourseNotFoundError),
        (410, DiscourseNotFoundError),
        (302, ConnectorContentError),
        (422, ConnectorContentError),
        (408, ConnectorProviderUnavailableError),
        (500, ConnectorProviderUnavailableError),
    ],
)
async def test_statuses(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        await ask(lambda request: httpx.Response(status, headers={"location": "https://x.test"}))


@pytest.mark.parametrize(
    ("answer", "seconds"),
    [
        (httpx.Response(429, headers={"Retry-After": "7"}), 7),
        (httpx.Response(429, json={"extras": {"wait_seconds": 12}}), 12),
        (httpx.Response(429, text="slow down"), 60),
        (httpx.Response(429, json={"extras": None}), 60),
    ],
)
async def test_waits(answer: httpx.Response, seconds: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(lambda request: answer)
    assert caught.value.retry_after_seconds == seconds


async def test_broken_and_oversized_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    for content in (b"<html>", b"[1]", b"[" * 100_000):
        with pytest.raises(ConnectorProviderUnavailableError):
            await ask(lambda request, c=content: httpx.Response(200, content=c))

    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("x", request=request)

    with pytest.raises(ConnectorProviderUnavailableError):
        await ask(refuse)
    async with discourse_client(
        ACCOUNT, httpx.MockTransport(lambda r: httpx.Response(200, json={}))
    ) as client:
        with pytest.raises(ConnectorProviderUnavailableError, match="not a list"):
            await client.array("/x.json")
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 5)
    with pytest.raises(ConnectorContentError, match="too large"):
        await ask(lambda request: httpx.Response(200, json={"long": "answer"}))


def post(number: int) -> dict[str, Any]:
    return {"id": number, "post_type": 1, "hidden": False, "cooked": "x"}


class Answers:
    def __init__(self, stream: Any, first: list[Any]) -> None:
        self.stream, self.first = stream, first
        self.asked: list[int] = []

    async def get(self, path: str, params: Any = ()) -> dict[str, Any]:
        await asyncio.sleep(0)
        if params:
            wanted = [value for _, value in params]
            self.asked.append(len(wanted))
            return {"post_stream": {"posts": [post(n) for n in wanted]}}
        return {
            "id": 1,
            "category_id": 5,
            "archetype": "regular",
            "visible": True,
            "post_stream": {"posts": self.first, "stream": self.stream},
        }


async def test_long_topics_are_read_in_batches_and_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    answers: Any = Answers(list(range(1, 131)), [post(n) for n in range(1, 21)])
    topic = await open_topic(answers, 1)
    assert topic is not None and not topic.truncated
    assert len(await read_posts(answers, topic)) == 130
    assert answers.asked == [50, 50, 10]
    monkeypatch.setattr(topics_module, "MAX_POSTS", 30)
    topic = await open_topic(answers, 1)
    assert topic is not None and topic.truncated and len(topic.rest) == 10
    # A very long topic does not name its posts.
    topic = await open_topic(Answers(None, [post(1)]), 1)  # type: ignore[arg-type]
    assert topic is not None and topic.truncated and topic.rest == []


async def test_a_topic_without_posts() -> None:
    class NoPosts(Answers):
        async def get(self, path: str, params: Any = ()) -> dict[str, Any]:
            data = await super().get(path, params)
            data["post_stream"] = None
            return data

    with pytest.raises(ConnectorContentError):
        await open_topic(NoPosts([], []), 1)  # type: ignore[arg-type]


def test_markup_is_taken_apart_in_one_pass() -> None:
    assert html_to_text("a &lt;b&gt; 3 < 4 <!-- no > --> z<br/>u") == "a <b> 3 < 4 z\nu"
    assert html_to_text('<img alt="a > &quot;b&quot;"> <img data-alt="c"> <IMG ALT=\'d\'>') == (
        'a > "b" d'
    )
    assert html_to_text("<script>if(a<b)</script>k</script>l<style>x") == "kl"
    assert html_to_text("<!doctype x>k<!-- open") == "k"
    assert html_to_text("x <a href=\"q'>v</a>") == "x v"
    # Python reads no number of thousands of digits.
    assert html_to_text(f"a &#{'9' * 5000}; b") == "a \ufffd b"


@pytest.mark.parametrize(
    "part", ["<", "<a ", "<a x='", "<!--", "<![x", "</", "&", "&#1", " \n", "<script>", "<pre> "]
)
def test_hostile_markup_stays_fast(part: str) -> None:
    started = time.process_time()
    html_to_text("<p>" + part * (200_000 // len(part)))
    assert time.process_time() - started < 3


@pytest.mark.parametrize("host", ["010.0.0.1", "127.0.0.1", "169.254.169.254", "0.0.0.0"])
async def test_a_numeric_address_must_be_public(host: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Whatever way the number is written, the address that is used is the one checked."""

    async def resolve(name: str, port: int) -> list[str]:
        return ["10.0.0.1" if name == "010.0.0.1" else name]

    monkeypatch.setattr(egress_guard, "_resolver", resolve)
    with pytest.raises(ConnectorPermissionError):
        async with discourse_client(parse_account(credential(f"https://{host}"))):
            raise AssertionError("not reached")


def test_two_forums_of_one_host_are_apart() -> None:
    sites = {
        parse_account(credential(f"https://forum.example.com{path}")).site
        for path in ("", "/a", "/A")
    }
    assert len(sites) == 3


def test_half_a_character_does_not_end_a_run() -> None:
    posts = [{"id": 1, "cooked": "<p>a \ud83d</p>", "username": "x"}]
    text = topic_text({"title": "T \ud83d"}, 1, "C", posts, truncated=False)
    assert text.startswith("T ?\n") and text.encode("utf-8")
