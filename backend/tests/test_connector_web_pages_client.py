"""Web pages connector: every request goes to a checked public address, on one host, with limits."""

from __future__ import annotations

import asyncio
import gzip
from collections.abc import AsyncIterator

import httpx
import pytest

from app.domains.connectors.providers.web_pages import client as client_module
from app.domains.connectors.providers.web_pages.client import (
    ElsewhereError,
    UnreadableAnswerError,
    WebClient,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from tests.test_connector_web_pages_fake import HOST, PUBLIC_IP, Reply, Website, forward, html

START = f"https://{HOST}/"


@pytest.fixture
def website(monkeypatch: pytest.MonkeyPatch) -> Website:
    return Website(monkeypatch)


async def get(website: Website, reply: Reply, *, limit: int = 1000, cut: bool = False) -> bytes:
    website.replies["/"] = reply
    async with WebClient(HOST, transport=website.transport()) as client:
        return (await client.get(START, limit=limit, cut=cut)).body


async def test_a_request_goes_to_the_checked_address(website: Website) -> None:
    assert b"hello" in await get(website, html("hello"))
    request = website.requests[0]
    assert (request.url.host, request.url.scheme) == (PUBLIC_IP, "https")
    assert request.headers["host"] == HOST
    # The certificate is checked against the name, not the address.
    assert request.extensions["sni_hostname"] == HOST
    assert request.headers["user-agent"].startswith("RudixBot/1.0")
    assert "authorization" not in request.headers


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.0.0.8",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "0.0.0.0",
        "::1",
        "fe80::1",
        "fd00:ec2::254",
        "::ffff:169.254.169.254",
        "64:ff9b::7f00:1",
    ],
)
async def test_private_addresses_are_never_asked(website: Website, address: str) -> None:
    website.addresses = [PUBLIC_IP, address]
    with pytest.raises(ConnectorPermissionError, match="public website"):
        await get(website, html("secret"))
    assert website.requests == []


async def test_the_address_is_checked_again_after_a_redirect(website: Website) -> None:
    def rebind(request: httpx.Request) -> httpx.Response:
        website.addresses = ["127.0.0.1"]
        return forward("/next")

    website.replies["/next"] = html("secret")
    with pytest.raises(ConnectorPermissionError):
        await get(website, rebind)
    assert website.asked == ["/"]


async def test_a_name_that_is_not_found_is_an_outage(website: Website) -> None:
    website.addresses = []
    with pytest.raises(ConnectorProviderUnavailableError):
        await get(website, html("x"))


async def test_redirects_on_the_same_host(website: Website) -> None:
    website.replies |= {"/": forward(f"http://{HOST}/b"), "/b": html("there")}
    async with WebClient(HOST, transport=website.transport()) as client:
        answer = await client.get(START, limit=1000)
    assert (answer.address, answer.redirected) == (f"https://{HOST}/b", True)
    assert all(request.url.scheme == "https" for request in website.requests)


@pytest.mark.parametrize(
    "location",
    [
        "https://evil.test/",
        "https://169.254.169.254/latest",
        f"https://{HOST}:8443/",
        f"https://u:p@{HOST}/",
        "file:///etc/passwd",
        "/",
    ],
)
async def test_other_redirects_are_not_followed(website: Website, location: str) -> None:
    with pytest.raises(ElsewhereError) as caught:
        await get(website, forward(location))
    assert "evil" not in str(caught.value)
    assert set(website.asked) == {"/"} and len(website.asked) <= 6


async def test_a_redirect_to_a_forbidden_page_is_not_asked(website: Website) -> None:
    website.replies["/"] = forward("/private")
    async with WebClient(HOST, transport=website.transport()) as client:
        with pytest.raises(ElsewhereError):
            await client.get(START, limit=1000, may_read=lambda target: "private" not in target)
    assert website.asked == ["/"]


async def test_no_cookie_is_sent_back(website: Website) -> None:
    website.replies["/"] = html("x", **{"set-cookie": "session=1; Path=/"})
    async with WebClient(HOST, transport=website.transport()) as client:
        await client.get(START, limit=1000)
        await client.get(START, limit=1000)
    assert "cookie" not in website.requests[1].headers


async def _chunks(*parts: bytes) -> AsyncIterator[bytes]:
    for part in parts:
        yield part


def packed(*parts: bytes, how: str = "gzip") -> Reply:
    return lambda _: httpx.Response(200, content=_chunks(*parts), headers={"content-encoding": how})


async def test_sizes(website: Website) -> None:
    with pytest.raises(UnreadableAnswerError, match="too large"):
        await get(website, html("a" * 2000))
    assert len(await get(website, html("a" * 2000), cut=True)) == 1000
    assert await get(website, packed(gzip.compress(b"small"))) == b"small"
    # A few bytes that unpack to 50 MB.
    bomb = gzip.compress(b"a" * 50_000_000)
    with pytest.raises(UnreadableAnswerError, match="too large"):
        await get(website, packed(bomb), limit=100_000)
    assert len(await get(website, packed(bomb), limit=100_000, cut=True)) == 100_000


async def test_every_part_of_a_packed_answer_is_read(website: Website) -> None:
    """The first part alone would look like a page or sitemap that lost its end."""
    parts = gzip.compress(b"one, ") + gzip.compress(b"two")
    assert await get(website, packed(parts)) == b"one, two"
    assert await get(website, packed(parts, b"\0\0")) == b"one, two"
    with pytest.raises(UnreadableAnswerError, match="too large"):
        await get(website, packed(gzip.compress(b"a" * 600) * 2))
    assert len(await get(website, packed(gzip.compress(b"a" * 600) * 2), cut=True)) == 1000


async def test_damaged_answers(website: Website) -> None:
    with pytest.raises(UnreadableAnswerError, match="damaged"):
        await get(website, packed(b"no gzip"))
    with pytest.raises(UnreadableAnswerError, match="not complete"):
        await get(website, packed(gzip.compress(b"small")[:-9]))
    with pytest.raises(UnreadableAnswerError, match="too many parts"):
        await get(website, packed(gzip.compress(b"") * 200), limit=100_000)
    with pytest.raises(UnreadableAnswerError, match="nobody asked"):
        await get(website, packed(b"x", how="br"))


@pytest.mark.parametrize(
    ("reply", "seconds"),
    [
        (httpx.Response(429, headers={"retry-after": "120"}), 120),
        (httpx.Response(429), 60),
        (httpx.Response(503, headers={"retry-after": "5"}), 5),
    ],
)
async def test_limits(website: Website, reply: httpx.Response, seconds: int) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await get(website, reply)
    assert caught.value.retry_after_seconds == seconds


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(500),
        httpx.Response(503),
        httpx.Response(408),
        httpx.ConnectError("simulated"),
        httpx.ReadTimeout("simulated"),
    ],
)
async def test_outages(website: Website, reply: Reply) -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        await get(website, reply)


async def test_an_answer_that_never_ends(website: Website, monkeypatch: pytest.MonkeyPatch) -> None:
    async def forever() -> AsyncIterator[bytes]:
        yield b"a"
        await asyncio.Event().wait()

    monkeypatch.setattr(client_module, "_ANSWER_SECONDS", 0.02)
    with pytest.raises(ConnectorProviderUnavailableError):
        await get(website, lambda _: httpx.Response(200, content=forever()))
