"""Intercom connector: HTTP client, settings, texts, and who may read what."""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.intercom import client as client_module
from app.domains.connectors.providers.intercom.access import (
    article_access,
    conversation_access,
    live_addresses,
    teammate_group,
    teammates_only,
)
from app.domains.connectors.providers.intercom.client import intercom_client, next_cursor
from app.domains.connectors.providers.intercom.config import parse_settings
from app.domains.connectors.providers.intercom.normalizer import (
    MAX_TEXT_CHARS,
    html_to_text,
    moment,
    record_id,
    text_of,
    title_of,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_intercom_support import (
    FakeIntercom,
    article,
    credential,
    error,
    full,
    internal,
    talk,
)

LIVE = ("https://help.example.com/",)


async def _get(answer: Any, **settings: Any) -> dict[str, Any]:
    def handle(request: httpx.Request) -> httpx.Response:
        if isinstance(answer, Exception):
            raise answer
        return answer(request) if callable(answer) else answer

    async with intercom_client(credential(**settings), httpx.MockTransport(handle)) as client:
        return await client.get("/me")


@pytest.mark.parametrize(
    ("address", "host"),
    [
        ("app.intercom.com", "api.intercom.io"),
        ("app.eu.intercom.com", "api.eu.intercom.io"),
        ("app.au.intercom.com", "api.au.intercom.io"),
    ],
)
async def test_each_region_has_its_host(address: str, host: str) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        assert request.url.host == host
        assert request.headers["authorization"] == "Bearer placeholder-token"
        assert request.headers["intercom-version"] == "2.19"
        return httpx.Response(200, json={"ok": True})

    assert await _get(answer, workspace_address=address) == {"ok": True}


@pytest.mark.parametrize("address", [None, "", "evil.example", "app.intercom.com.evil.example", 5])
async def test_other_addresses_never_see_the_token(address: Any) -> None:
    def answer(request: httpx.Request) -> httpx.Response:
        raise AssertionError("a request was sent")

    with pytest.raises(ConnectorPermissionError, match="address"):
        await _get(answer, workspace_address=address)


async def test_no_token() -> None:
    with pytest.raises(ConnectorAuthError):
        await _get(httpx.Response(200, json={}), access_token=" ")


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (error(401, "unauthorized"), ConnectorAuthError),
        (httpx.Response(401, text="no json"), ConnectorAuthError),
        (httpx.Response(401, json={"errors": []}), ConnectorAuthError),
        (error(401, "token_unauthorized"), ConnectorPermissionError),
        (error(403), ConnectorPermissionError),
        (error(404), ConnectorContentError),
        (error(422), ConnectorContentError),
        (error(503), ConnectorProviderUnavailableError),
        (
            httpx.Response(302, headers={"location": "https://evil.example/"}),
            ConnectorProviderUnavailableError,
        ),
        (httpx.ReadTimeout("slow"), ConnectorProviderUnavailableError),
        (httpx.Response(200, text="<html>"), ConnectorProviderUnavailableError),
        (httpx.Response(200, json=[1]), ConnectorProviderUnavailableError),
    ],
)
async def test_errors(answer: Any, expected: type[Exception]) -> None:
    with pytest.raises(expected) as caught:
        await _get(answer)
    assert "placeholder-token" not in str(caught.value)


async def test_oversized_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(client_module, "MAX_RESPONSE_BYTES", 10)
    with pytest.raises(ConnectorContentError, match="too large"):
        await _get(httpx.Response(200, json={"text": "x" * 50}))


@pytest.mark.parametrize(
    ("headers", "low", "high"),
    [
        ({"X-RateLimit-Reset": "in 300 seconds"}, 200, 301),
        ({"X-RateLimit-Reset": "0"}, 1, 1),
        ({"X-RateLimit-Reset": "99999999999"}, 3600, 3600),
        ({"X-RateLimit-Reset": "soon"}, 10, 10),
        ({}, 10, 10),
        ({"Retry-After": "42"}, 42, 42),
    ],
)
async def test_rate_limit_wait(headers: dict[str, str], low: int, high: int) -> None:
    if headers.get("X-RateLimit-Reset") == "in 300 seconds":
        # Counted from now and not from when the tests were loaded.
        headers = {"X-RateLimit-Reset": str(int(time.time()) + 300)}
    with pytest.raises(ConnectorRateLimitError) as caught:
        await _get(error(429, "rate_limit_exceeded", **headers))
    assert low <= caught.value.retry_after_seconds <= high


@pytest.mark.parametrize(
    "answer",
    [
        {"pages": {"page": 1, "total_pages": 1}},
        {"data": []},
        {"data": [], "pages": {"page": 1}},
        {"data": [], "pages": {"page": 2, "total_pages": 5}},
    ],
)
async def test_page_without_what_it_needs_is_an_error(answer: dict[str, Any]) -> None:
    fake = FakeIntercom()
    fake.answers["/articles"] = [httpx.Response(200, json=answer)]
    with pytest.raises(ConnectorProviderUnavailableError):
        await full(fake, credential())


def test_search_cursor() -> None:
    assert next_cursor({"pages": {"next": None}}, None) is None
    assert next_cursor({"pages": {"next": {"starting_after": "b"}}}, "a") == "b"
    bad: list[dict[str, Any]] = [
        {},
        {"pages": {"next": {"starting_after": "a"}}},
        {"pages": {"next": {"page": 2}}},
        {"pages": {"next": "https://evil.example/"}},
    ]
    for data in bad:
        with pytest.raises(ConnectorProviderUnavailableError):
            next_cursor(data, "a")


def test_settings() -> None:
    settings = parse_settings(credential())
    assert (settings.articles, settings.internal, settings.conversations) == (True, True, False)
    # Anything but an explicit yes keeps customers' data out.
    assert not parse_settings(credential(include_conversations="true")).conversations
    for months in (0, 61, "12", True, None):
        with pytest.raises(ConnectorPermissionError, match="months"):
            parse_settings(credential(history_months=months))
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        parse_settings(credential(include_articles=False, include_internal_articles=False))


# -- access ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({}, ItemAccess.public()),
        ({"url": None}, teammates_only()),
        ({"url": "https://help.example.com.evil.example/en/articles/1"}, teammates_only()),
        ({"url": "https://offline.example.com/en/articles/1"}, teammates_only()),
        ({"help_center_audience": "restricted"}, teammates_only()),
        ({"help_center_audience": "all_users"}, teammates_only()),
        ({"help_center_audience": None}, ItemAccess.unknown()),
        ({"help_center_audience": "something new"}, ItemAccess.unknown()),
    ],
)
def test_article_access(change: dict[str, Any], expected: ItemAccess) -> None:
    assert article_access(article(1, **change), LIVE) == expected


def test_no_live_help_center_means_nothing_is_public() -> None:
    offline = {"website_turned_on": False, "url": "https://help.example.com"}
    assert live_addresses([offline, {"website_turned_on": True, "url": None}]) == ()
    assert live_addresses([{**offline, "website_turned_on": True}]) == LIVE
    assert article_access(article(1), ()) == teammates_only()


def test_conversation_access_names_the_assigned_teammate_only() -> None:
    readers = conversation_access(talk(1, team_assignee_id=3)).readers
    assert [(reader.kind.value, reader.provider_id) for reader in readers] == [("user", "7")]
    for nobody in (0, None, "7", True):
        assert conversation_access(talk(1, admin_assignee_id=nobody)) == ItemAccess.unknown()


async def test_teammates() -> None:
    fake = FakeIntercom()

    async def members(*groups: str) -> list[Any]:
        return await fake.adapter().fetch_group_members(
            group_ids=groups, decrypted_credential=credential()
        )

    [group] = await members("teammates", "other")
    assert [(m.provider_id, m.email) for m in group.members] == [
        ("1", "vera@example.com"),
        ("2", None),
    ]
    assert await members("other") == []
    fake.answers["/admins"] = [error(401, "token_unauthorized")]
    assert await members("teammates") == []
    fake.admins = fake.admins[1:]
    [group] = await members("teammates")
    assert [m.provider_id for m in group.members] == ["2"]


@pytest.mark.parametrize(
    "change", [{"email_verified": False}, {"email": None}, {"email": f"{'a' * 320}@example.com"}]
)
def test_address_that_is_not_verified_is_not_given(change: dict[str, Any]) -> None:
    connected = {"id": "1", "email": "vera@example.com", "email_verified": True, **change}
    assert teammate_group([{"id": "1"}, {}], connected).members[0].email is None


# -- texts -----------------------------------------------------------------------------------


def test_article_text_is_stable() -> None:
    first = article(
        1, body='<p>Look</p><img src="https://x.test/a?signature=1"><script>x()</script>'
    )
    second = {**first, "body": first["body"].replace("signature=1", "signature=2")}
    assert text_of("article", first) == text_of("article", second)
    assert text_of("article", first) == "Article 1\n\nIn short\n\nLook\n"
    assert html_to_text("<table><tr><td>a</td><td>b</td></tr></table>") == "a b"


def test_long_text_is_cut() -> None:
    text = text_of("internal", internal(1, body="x" * (MAX_TEXT_CHARS + 5)))
    assert text.endswith("[truncated]\n") and len(text) < MAX_TEXT_CHARS + 20


def test_conversation_text_leaves_out_notes_and_who_the_customer_is() -> None:
    def part(kind: str, body: str, author: Any, **extra: Any) -> dict[str, Any]:
        return {"part_type": kind, "body": body, "author": author, "created_at": 1000, **extra}

    olga = {"type": "admin", "name": "Olga", "email": "olga@example.com"}
    record = talk(
        5,
        created_at=900,
        source={
            "body": "<p>It leaks</p>",
            "author": {"type": "user", "name": "Carl", "email": "carl@example.com"},
        },
        conversation_parts={
            "conversation_parts": [
                part("comment", "<p>We send a new one</p>", olga),
                part("note", "He is difficult", olga),
                part("comment", "My card number", {"type": "user"}, redacted=True),
                part("close", "Bye", {"type": "admin", "name": None}),
                part("comment", "Did it help?", {"type": "bot", "name": "Fin"}),
                part("comment", "Yes", None),
                "junk",
            ]
        },
    )
    text = text_of("conversation", record)
    for wanted in ("Customer (", "It leaks", "Olga (", "We send", "Teammate (", "Bot (", "Yes"):
        assert wanted in text
    for private in ("Carl", "example.com", "difficult", "card number"):
        assert private not in text


def test_conversation_without_messages() -> None:
    bare = {"id": "5", "source": None, "conversation_parts": None}
    assert text_of("conversation", bare) == "Conversation 5\n"
    odd = {"id": "5", "source": {"subject": "<p>Hello</p>"}, "conversation_parts": {}}
    assert title_of("conversation", odd) == "Hello"


def test_values_that_are_missing() -> None:
    epoch = datetime(1970, 1, 1, tzinfo=UTC)
    assert [moment(value) for value in (None, "x", 10**30, 0)] == [epoch] * 4
    for value in (None, "", "a", "²"):
        with pytest.raises(ConnectorProviderUnavailableError, match="without an id"):
            record_id({"id": value})


async def test_addresses_of_items() -> None:
    fake = FakeIntercom()
    fake.articles = [article(1), article(2, url="http://help.example.com/2"), article(3, url=None)]
    fake.articles.append(article(4, url="https://help.example.com/" + "a" * 2048))
    fake.internal = [internal(10)]
    fake.talks = [talk(20)]
    items, _ = await full(fake, credential(include_conversations=True))
    here = "https://app.intercom.com/a/apps/ws1"
    assert {item_id: item.source_url for item_id, item in items.items()} == {
        "article:1": "https://help.example.com/en/articles/1",
        "article:2": f"{here}/knowledge-hub#article-2",
        "article:3": f"{here}/knowledge-hub#article-3",
        "article:4": f"{here}/knowledge-hub#article-4",
        "internal:10": f"{here}/knowledge-hub#internal-10",
        "conversation:20": f"{here}/conversations/20",
    }
