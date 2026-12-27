"""Egnyte: settings, the address of the customer, limits, and error mapping."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.egnyte import client as client_module
from app.domains.connectors.providers.egnyte.client import (
    EgnyteClient,
    EgnyteNotFoundError,
    folder_path,
)
from app.domains.connectors.providers.egnyte.config import parse_config, require_folders
from app.domains.connectors.providers.egnyte.registration import REGISTRATION
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

CONFIG = parse_config({"domain": "acme"})
Handler = Callable[[httpx.Request], httpx.Response]


@pytest.fixture(autouse=True)
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    waits: list[float] = []

    async def sleep(seconds: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(client_module.asyncio, "sleep", sleep)
    return waits


async def ask(handler: Handler, path: str = "/pubapi/v1/fs/Shared") -> Any:
    async with EgnyteClient(CONFIG, "placeholder", httpx.MockTransport(handler)) as client:
        return await client.get(path)


@pytest.mark.parametrize(
    "domain",
    [
        *("", None, 5, "Acme", "acme.evil", "acme/", "acme@evil", "acme:1", "acme#", "-acme"),
        *("acme-", "acme\n", "a" * 64, "ácme", "acme.egnyte.com", "127.0.0.1", "evil.test?"),
    ],
)
def test_only_one_host_label_is_accepted(domain: object) -> None:
    with pytest.raises(ConnectorPermissionError, match="domain"):
        parse_config({"domain": domain})
    assert REGISTRATION.oauth is not None
    with pytest.raises(ValueError, match="domain"):
        # The sign-in checks the same; only a trailing line break is trimmed there.
        REGISTRATION.oauth.resolve_endpoint(
            REGISTRATION.oauth.token_endpoint, {"domain": f"{domain or ''}."}
        )


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"folders": "abc"}, "folders"),
        ({"folders": ["../Private"]}, "folders"),
        ({"folders": [5]}, "folders"),
        ({"file_types": "pdf"}, "file types"),
        ({"file_types": ["exe"]}, "file types"),
        ({"max_file_size_mb": 0}, "file size"),
        ({"max_file_size_mb": 101}, "file size"),
        ({"max_file_size_mb": True}, "file size"),
    ],
)
def test_bad_settings_are_named(values: dict[str, Any], message: str) -> None:
    with pytest.raises(ConnectorPermissionError, match=message):
        parse_config({"domain": "acme", **values})


def test_settings_have_safe_defaults() -> None:
    config = parse_config({"domain": "acme", "folders": ["b", "a", "a"], "file_types": ["PDF"]})
    assert (config.folders, config.file_types, config.max_bytes) == (("a", "b"), ("pdf",), 25 << 20)
    assert config.mime_for("Plan.PDF") == "application/pdf"
    assert [config.mime_for(name) for name in (".pdf", "pdf", "a.exe")] == [None] * 3
    assert require_folders(config) is config
    assert parse_config({"domain": "acme", "folders": ["b"]}, source_id="x").folders == ("x",)
    with pytest.raises(ConnectorPermissionError, match="at least one"):
        require_folders(CONFIG)
    many = parse_config({"domain": "acme", "folders": [str(n) for n in range(51)]})
    with pytest.raises(ConnectorPermissionError, match="at most 50"):
        require_folders(many)


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (400, ConnectorPermissionError),
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, EgnyteNotFoundError),
        (408, ConnectorProviderUnavailableError),
        (500, ConnectorProviderUnavailableError),
        (503, ConnectorProviderUnavailableError),
    ],
)
async def test_errors_say_what_to_do(status: int, error: type[Exception]) -> None:
    with pytest.raises(error) as caught:
        await ask(lambda _: httpx.Response(status, text="Ann's secret plan"))
    assert type(caught.value) is error
    assert "Ann" not in str(caught.value)


async def test_a_redirect_is_never_followed() -> None:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.host)
        assert request.method == "GET"
        return httpx.Response(302, headers={"location": "https://evil.test/"})

    with pytest.raises(ConnectorProviderUnavailableError):
        await ask(handler)
    async with EgnyteClient(CONFIG, "placeholder", httpx.MockTransport(handler)) as client:
        with pytest.raises(ConnectorProviderUnavailableError):
            await client.download("f", 10)
    assert asked == ["acme.egnyte.com"] * 2


@pytest.mark.parametrize("content", [b"{", b"[]", b"<html>"])
async def test_an_answer_that_is_no_object(content: bytes) -> None:
    with pytest.raises(ConnectorProviderUnavailableError):
        await ask(lambda _: httpx.Response(200, content=content))


async def test_no_content_and_a_lost_connection() -> None:
    assert await ask(lambda _: httpx.Response(204)) is None
    async with EgnyteClient(
        CONFIG, "placeholder", httpx.MockTransport(lambda _: httpx.Response(204))
    ) as client:
        with pytest.raises(ConnectorProviderUnavailableError, match="empty"):
            await client.require("/pubapi/v1/events/cursor")

    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("no", request=request)

    with pytest.raises(ConnectorProviderUnavailableError, match="unreachable"):
        await ask(broken)


@pytest.mark.parametrize(
    ("status", "headers"),
    [
        (429, {"Retry-After": "600"}),
        (409, {"Retry-After": "600"}),
        (403, {"Retry-After": "600"}),
        (403, {"Retry-After": "600", "X-Mashery-Error-Code": "ERR_403_DEVELOPER_OVER_RATE"}),
    ],
)
async def test_every_form_of_a_limit_waits_as_long_as_asked(
    status: int, headers: dict[str, str], slept: list[float]
) -> None:
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(lambda _: httpx.Response(status, headers=headers))
    assert caught.value.retry_after_seconds == 600
    assert slept == []


async def test_a_limit_without_a_time() -> None:
    code = {"X-Mashery-Error-Code": "ERR_403_DEVELOPER_OVER_RATE"}
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(lambda _: httpx.Response(403, headers=code))
    assert caught.value.retry_after_seconds == 60
    used = {"X-Accesstoken-Quota-Current": "1000", "X-Accesstoken-Quota-Allotted": "1000"}
    with pytest.raises(ConnectorRateLimitError) as caught:
        await ask(lambda _: httpx.Response(403, headers=used))
    # Until the count starts again at midnight.
    assert caught.value.retry_after_seconds is not None
    assert 0 < caught.value.retry_after_seconds <= 86_400


async def test_a_second_too_early_is_asked_again(slept: list[float]) -> None:
    answers = [httpx.Response(429, headers={"Retry-After": "1"}) for _ in range(3)]
    answers.append(httpx.Response(200, json={"ok": True}))
    assert await ask(lambda _: answers.pop(0)) == {"ok": True}
    assert slept == [1, 1, 1]
    with pytest.raises(ConnectorRateLimitError):
        await ask(lambda _: httpx.Response(429, headers={"Retry-After": "1"}))


async def test_it_slows_down_before_the_limit_per_second(slept: list[float]) -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        full = {"X-Accesstoken-Qps-Current": "2", "X-Accesstoken-Qps-Allotted": "2"}
        return httpx.Response(200, json={}, headers=full)

    async with EgnyteClient(CONFIG, "placeholder", httpx.MockTransport(handler)) as client:
        await client.get("/a")
        assert slept == []
        await client.get("/b")
    assert slept == [1]


async def test_a_download_stops_at_the_size_limit() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"12345")

    async with EgnyteClient(CONFIG, "placeholder", httpx.MockTransport(handler)) as client:
        assert await client.download("f/1", 5) == b"12345"
        assert await client.download("f/1", 4) is None
    assert seen[0].url.raw_path == b"/pubapi/v1/fs-content/ids/file/f%2F1"
    assert seen[0].headers["authorization"] == "Bearer placeholder"
    async with EgnyteClient(
        CONFIG, "placeholder", httpx.MockTransport(lambda _: httpx.Response(404))
    ) as client:
        with pytest.raises(ConnectorContentError):
            await client.download("f", 5)


def test_every_part_of_a_path_is_encoded() -> None:
    path = folder_path("/Shared/example?path/$a & b/۱")
    assert path == "/pubapi/v1/fs/Shared/example%3Fpath/%24a%20%26%20b/%DB%B1"
