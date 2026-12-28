"""ClickUp: every refusal, hostile addresses, limits, comments, and the Spaces to choose."""

from __future__ import annotations

import time
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.clickup import api
from app.domains.connectors.providers.clickup.client import ClickUpClient
from app.domains.connectors.providers.clickup.normalizer import file_mime, parse_time, task_item
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_clickup_support import ORG, TOKEN, Fake, ok


def _client(*answers: httpx.Response | Exception) -> ClickUpClient:
    left = list(answers)

    def handle(request: httpx.Request) -> httpx.Response:
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return ClickUpClient(TOKEN, transport=httpx.MockTransport(handle))


@pytest.mark.parametrize(
    ("answer", "error"),
    [
        (httpx.Response(401, json={"ECODE": "OAUTH_025"}), ConnectorAuthError),
        (httpx.Response(401, json={"ECODE": "OAUTH_023"}), ConnectorAuthError),
        (httpx.Response(401, content=b"no"), ConnectorAuthError),
        (httpx.Response(401, json=[]), ConnectorAuthError),
        (httpx.Response(401, json={"ECODE": "ACCESS_083"}), ConnectorPermissionError),
        (httpx.Response(403), ConnectorPermissionError),
        (httpx.Response(404), ConnectorPermissionError),
        (httpx.Response(408), ConnectorProviderUnavailableError),
        (httpx.Response(502), ConnectorProviderUnavailableError),
        (httpx.Response(302, headers={"location": "https://example.test"}), ConnectorContentError),
        (httpx.Response(200, content=b"<html>"), ConnectorProviderUnavailableError),
        (ok([]), ConnectorProviderUnavailableError),
        (httpx.ConnectError("x"), ConnectorProviderUnavailableError),
    ],
)
async def test_refusals(answer: httpx.Response | Exception, error: type[Exception]) -> None:
    async with _client(answer) as client:
        with pytest.raises(error):
            await client.get_object("/v2/team")


@pytest.mark.parametrize(
    ("headers", "low", "high"),
    [
        ({"X-RateLimit-Reset": "+30"}, 29, 30),
        ({"X-RateLimit-Reset": "1"}, 1, 1),
        ({"Retry-After": "7"}, 7, 7),
        ({}, 60, 60),
    ],
)
async def test_how_long_to_wait(headers: dict[str, str], low: int, high: int) -> None:
    # "+30" stands for a reset that many seconds from the time the test runs.
    headers = {
        name: str(int(time.time()) + int(value)) if value.startswith("+") else value
        for name, value in headers.items()
    }
    async with _client(httpx.Response(429, headers=headers)) as client:
        with pytest.raises(ConnectorRateLimitError) as caught:
            await client.get("/v2/team")
    assert low <= caught.value.retry_after_seconds <= high


def test_no_token() -> None:
    with pytest.raises(ConnectorAuthError):
        ClickUpClient("")


async def test_an_answer_that_is_too_large(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.clickup.client.MAX_JSON_BYTES", 3)
    async with _client(ok({"teams": []})) as client:
        with pytest.raises(ConnectorContentError, match="larger"):
            await client.get("/v2/team")


@pytest.mark.parametrize(
    "address",
    [
        None,
        "https://[",
        "https://host:port/f",
        "http://a.p.clickup-attachments.com/f",
        "https://a.p.clickup-attachments.com:8443/f",
        "https://user@a.p.clickup-attachments.com/f",
        "https://clickup-attachments.com.evil.test/f",
        "https://api.clickup.com/api/v2/team",
    ],
)
async def test_hostile_file_addresses(address: str | None) -> None:
    async with _client() as client:
        with pytest.raises(ConnectorContentError, match="usable address"):
            await client.download(address, max_bytes=10)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (429, ConnectorRateLimitError),
        (503, ConnectorProviderUnavailableError),
        (302, ConnectorContentError),
        (401, ConnectorContentError),
    ],
)
async def test_file_refusals(status: int, error: type[Exception]) -> None:
    async with _client(httpx.Response(status)) as client:
        with pytest.raises(error):
            await client.download("https://a.p.clickup-attachments.com/f", max_bytes=10)


async def test_the_token_goes_to_the_api_only() -> None:
    fake = Fake()
    found, _ = await fake.full()
    await fake.download(next(key for key in found if key.startswith("file:")))
    fake.adapter = type(fake.adapter)(transport=fake.adapter._transport)
    await fake.download(next(key for key in found if key.startswith("file:")))
    for request in fake.requests:
        sent = "authorization" in request.headers
        assert sent == (request.url.host == "api.clickup.com")
        assert request.method == "GET"


def _comment(number: int, replies: str = "0") -> dict[str, Any]:
    return {"id": str(number), "date": str(number), "comment_text": "x", "reply_count": replies}


async def test_comments_are_paged_by_the_last_one() -> None:
    first = [_comment(n, "1" if n > 76 else "0") for n in range(100, 75, -1)]
    second = [first[-1], _comment(1)]
    threads = [ok({"comments": [_comment(1000 + n)]}) for n in range(api.MAX_THREADS)]
    async with _client(ok({"comments": first}), ok({"comments": second}), *threads) as client:
        found, cut = await api.comments_of(client, "t")
    assert len(found) == 26 + 24 and not cut


async def test_comments_that_are_left_out(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api, "MAX_COMMENT_PAGES", 1)
    page = [_comment(n) for n in range(25)]
    async with _client(ok({"comments": page})) as client:
        found, cut = await api.comments_of(client, "t")
    assert len(found) == 25 and cut


async def test_the_same_comments_again() -> None:
    page = ok({"comments": [_comment(n) for n in range(25)]})
    async with _client(page, page) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await api.comments_of(client, "t")


@pytest.mark.parametrize("body", [{}, {"comments": "x"}, {"comments": [1]}])
async def test_a_missing_list_is_an_error(body: dict[str, Any]) -> None:
    async with _client(ok(body)) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await api.comments_of(client, "t")


async def test_spaces_to_choose_from() -> None:
    fake = Fake()
    first = await fake.adapter.discover_sources(decrypted_credential=fake.credential)
    assert [s.provider_source_id for s in first.sources] == ["9001:111", "9001:222", "9001:333"]
    assert first.sources[0].name == "Office (Makers alpha)" and first.next_cursor == "9002"
    second = await fake.adapter.discover_sources(
        decrypted_credential=fake.credential, cursor=first.next_cursor, query="SIDE"
    )
    assert [s.provider_source_id for s in second.sources] == ["9002:999"]
    assert second.next_cursor is None
    with pytest.raises(ConnectorContentError):
        await fake.adapter.discover_sources(decrypted_credential=fake.credential, cursor="1")
    fake.replies["/api/v2/team"] = ok({"teams": []})
    empty = await fake.adapter.discover_sources(decrypted_credential=fake.credential)
    assert empty.sources == [] and empty.next_cursor is None


async def test_a_workspace_that_the_sign_in_lost() -> None:
    fake = Fake()
    fake.replies["/api/v2/team"] = ok({"teams": []})
    with pytest.raises(ConnectorPermissionError, match="Workspace"):
        await fake.full()


async def test_long_texts_are_read_again(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.domains.connectors.providers.clickup.adapter.MAX_REMEMBERED_CHARS", 0)
    fake = Fake()
    await fake.full()
    before = len(fake.requests)
    assert await fake.download(f"task:{fake.service.first}")
    assert len(fake.requests) > before


def test_small_things() -> None:
    assert parse_time("nonsense", None, "1000").timestamp() == 1
    assert parse_time("9" * 30).year == 1970
    odd = {"id": "a", "title": "n.txt", "size": 0}
    assert file_mime(odd) is None
    assert file_mime({"id": "../a", "title": "n.txt"}) is None
    assert file_mime({"id": "a", "title": ".txt"}) is None
    assert file_mime({"id": "a", "title": "n.pdf"}) == "application/pdf"
    item = task_item(ORG, {"id": "a", "url": "https://evil.test/x"}, "t", ItemAccess.unknown())
    assert item.source_url == "https://app.clickup.com/t/a" and item.title == "Untitled task"
