"""Pipedrive connector: the HTTP client, settings, and pure functions."""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.pipedrive.access import Directory, User, all_may_read
from app.domains.connectors.providers.pipedrive.client import (
    MAX_FILE_BYTES,
    PipedriveClient,
    PipedriveNotFoundError,
    rate_limit_wait,
)
from app.domains.connectors.providers.pipedrive.config import PipedriveConfig, company_origin
from app.domains.connectors.providers.pipedrive.normalizer import (
    file_name,
    html_to_text,
    money,
    parse_time,
    record_id,
)
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

ORIGIN = "https://acme.pipedrive.com"


def client(handler: Any, sleeps: list[float] | None = None) -> PipedriveClient:
    async def sleep(seconds: float) -> None:
        assert sleeps is not None
        sleeps.append(seconds)

    return PipedriveClient(
        ORIGIN, "placeholder", transport=httpx.MockTransport(handler), sleep=sleep
    )


@pytest.mark.parametrize(
    "value",
    [
        None,
        "http://acme.pipedrive.com",
        "https://pipedrive.com",
        "https://oauth.pipedrive.com",
        "https://api.pipedrive.com",
        "https://a.b.pipedrive.com",
        "https://acme.pipedrive.com.example.com",
        "https://acme.pipedrive.com:8443",
        "https://acme.pipedrive.com:x",
        "https://user@acme.pipedrive.com",
        "https://acme.pipedrive.com/api",
        "https://acme.pipedrive.com?x=1",
        "https://acme.pipedrive.com#x",
        "https://127.0.0.1",
    ],
)
def test_only_a_company_host_gets_the_token(value: Any) -> None:
    with pytest.raises(ConnectorAuthError):
        company_origin(value)


def test_settings() -> None:
    credential = {"access_token": "placeholder", "api_domain": f"{ORIGIN}/"}
    config = PipedriveConfig.parse(credential)
    assert config.origin == ORIGIN and config.include_files and config.include_notes
    assert "placeholder" not in repr(config)
    with pytest.raises(ConnectorAuthError):
        PipedriveConfig.parse({"api_domain": ORIGIN})
    for objects in (["people"], "deals"):
        with pytest.raises(ConnectorContentError):
            PipedriveConfig.parse({**credential, "objects": objects})


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ConnectorContentError),
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, PipedriveNotFoundError),
        (410, PipedriveNotFoundError),
        (429, ConnectorRateLimitError),
        (500, ConnectorProviderUnavailableError),
    ],
)
async def test_error_table(status: int, error: type[Exception]) -> None:
    headers = {"x-ratelimit-reset": "60"}
    with pytest.raises(error):
        await client(lambda r: httpx.Response(status, headers=headers)).get("/api/v1/x")


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, text="<html>"),
        httpx.Response(200, json=[1]),
        httpx.Response(200, json={"success": False}),
        httpx.Response(302, headers={"location": "https://files.example.com/x"}),
    ],
)
async def test_answers_that_are_no_answers(response: httpx.Response) -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        await client(lambda r: response).get("/api/v1/x")


async def test_network_trouble() -> None:
    def fail(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    with pytest.raises(ConnectorProviderUnavailableError):
        await client(fail).get("/api/v1/x")


def test_how_long_to_wait() -> None:
    def wait(**headers: str) -> int:
        return rate_limit_wait(httpx.Headers(headers))

    assert wait() == 2
    assert wait(**{"retry-after": "7", "x-ratelimit-remaining": "3"}) == 7
    assert wait(**{"x-ratelimit-remaining": "0", "x-ratelimit-reset": "1.2"}) == 2
    assert wait(**{"x-ratelimit-remaining": "5", "x-ratelimit-reset": "1"}) == 3600
    assert wait(**{"x-ratelimit-reset": "inf"}) == 2


async def test_short_limits_are_waited_out_a_few_times() -> None:
    sleeps: list[float] = []
    limited = client(lambda r: httpx.Response(429), sleeps)
    with pytest.raises(ConnectorRateLimitError):
        await limited.get("/api/v1/x")
    assert sleeps == [2, 2, 2]


async def test_a_file_redirect_leaves_the_token_behind() -> None:
    seen: list[tuple[str, str | None]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append((request.url.host, request.headers.get("authorization")))
        if request.url.path.endswith("/download"):
            return httpx.Response(302, headers={"location": "/moved"})
        if request.url.path == "/moved":
            return httpx.Response(302, headers={"location": "https://files.example.com/x"})
        return httpx.Response(200, content=b"bytes")

    assert await client(handle).download(5) == b"bytes"
    assert seen == [
        ("acme.pipedrive.com", "Bearer placeholder"),
        ("acme.pipedrive.com", "Bearer placeholder"),
        ("files.example.com", None),
    ]


@pytest.mark.parametrize(
    "location", ["http://files.example.com/x", "https://127.0.0.1/x", f"{ORIGIN}/again"]
)
async def test_bad_file_redirects(location: str) -> None:
    handler = lambda r: httpx.Response(302, headers={"location": location})  # noqa: E731
    with pytest.raises(ConnectorContentError):
        await client(handler).download(5)


async def test_a_file_over_the_limit_is_not_read() -> None:
    big = lambda r: httpx.Response(200, content=b"x" * (MAX_FILE_BYTES + 1))  # noqa: E731
    with pytest.raises(ConnectorContentError):
        await client(big).download(5)


def test_who_may_see_a_name() -> None:
    people = {1: User("a", None, True), 2: User("b", None, True), 3: User("c", None, False)}
    directory = Directory(users=people, complete=True, fingerprint="f")
    everyone = ItemAccess.restricted([AccessPrincipal.group("users:2")])
    two = ItemAccess.restricted([AccessPrincipal.user("2")])
    assert all_may_read(everyone, frozenset({1, 2}), directory)
    assert not all_may_read(everyone, frozenset({1}), directory)
    assert all_may_read(two, frozenset({2}), directory)
    assert not all_may_read(two, frozenset({1}), directory)
    assert not all_may_read(two, None, directory)
    assert not all_may_read(ItemAccess.unknown(), frozenset({1, 2}), directory)
    assert directory.name("1") is None and directory.name(9) is None


def test_pure_functions() -> None:
    assert html_to_text("<p>a&nbsp;b</p><script>no</script><ul><li>c<br>d</li></ul>") == "a b\nc\nd"
    assert html_to_text(None) == ""
    assert money(5.5, "EUR") == "5.5 EUR" and money(None, "EUR") is None
    assert money(True, "EUR") is None and money(10**16, "EUR") == str(10**16)
    assert parse_time("2026-01-02 03:04:05") == parse_time("2026-01-02T03:04:05Z")
    assert parse_time("soon").year == 1970
    assert record_id("deal", 5) == "5" and record_id("deal", True) is None
    assert record_id("lead", "../x") is None and record_id("deal", "5/x") is None
    assert file_name({"file_name": "a\\b/c.pdf"}) == "c.pdf"
    assert file_name({"id": 4}) == "file-4"
