from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.domains.connectors.providers.microsoft_sharepoint_onedrive import adapter as mod
from app.domains.connectors.providers.microsoft_sharepoint_onedrive.adapter import (
    MicrosoftSharePointOneDriveConnectorAdapter,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

GRAPH = "https://graph.microsoft.com/v1.0"
_REAL = httpx.AsyncClient


def _install(
    monkeypatch: pytest.MonkeyPatch, handler: Callable[[httpx.Request], httpx.Response]
) -> list[float]:
    sleeps: list[float] = []

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return _REAL(*args, **kwargs)

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(mod.httpx, "AsyncClient", factory)
    monkeypatch.setattr(mod.asyncio, "sleep", fake_sleep)
    return sleeps


@pytest.mark.asyncio
async def test_request_retries_with_backoff_then_succeeds(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    def flaky(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        if attempts["n"] < 3:
            return httpx.Response(503)
        return httpx.Response(200, json={"ok": True})

    sleeps = _install(monkeypatch, flaky)
    adapter = MicrosoftSharePointOneDriveConnectorAdapter(max_retries=2)
    assert await adapter._request_json(access_token="t", url=f"{GRAPH}/x") == {"ok": True}
    assert attempts["n"] == 3 and sleeps == [1, 2]


@pytest.mark.asyncio
async def test_request_exhausts_retries_with_safe_error(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"n": 0}

    def always_503(request: httpx.Request) -> httpx.Response:
        attempts["n"] += 1
        return httpx.Response(503, text="upstream secret")

    _install(monkeypatch, always_503)
    adapter = MicrosoftSharePointOneDriveConnectorAdapter(max_retries=1)
    with pytest.raises(ConnectorProviderUnavailableError, match="503") as exc:
        await adapter._request_json(access_token="t", url=f"{GRAPH}/x")
    assert attempts["n"] == 2 and "secret" not in str(exc.value)


@pytest.mark.asyncio
async def test_auth_missing_and_rate_limit_errors_are_not_retried(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = MicrosoftSharePointOneDriveConnectorAdapter(max_retries=3)
    for code, exc in (
        (401, ConnectorAuthError),
        (403, ConnectorPermissionError),
        (404, ConnectorContentError),
        (429, ConnectorRateLimitError),
    ):
        calls = {"n": 0}

        def handler(
            request: httpx.Request, code: int = code, calls: dict = calls
        ) -> httpx.Response:
            calls["n"] += 1
            return httpx.Response(code, headers={"Retry-After": "2"})

        sleeps = _install(monkeypatch, handler)
        with pytest.raises(exc):
            await adapter._request_json(access_token="t", url=f"{GRAPH}/y")
        assert calls["n"] == 1 and sleeps == []


@pytest.mark.asyncio
async def test_unexpected_status_timeout_and_bad_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = MicrosoftSharePointOneDriveConnectorAdapter(max_retries=1)
    _install(monkeypatch, lambda r: httpx.Response(418))
    with pytest.raises(ConnectorProviderUnavailableError, match="request failed"):
        await adapter._request_json(access_token="t", url=f"{GRAPH}/z")

    def timeout(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    _install(monkeypatch, timeout)
    with pytest.raises(ConnectorProviderUnavailableError, match="request failed"):
        await adapter._request_json(access_token="t", url=f"{GRAPH}/z")

    _install(monkeypatch, lambda r: httpx.Response(200, json=["not", "a", "dict"]))
    with pytest.raises(ConnectorProviderUnavailableError, match="invalid payload"):
        await adapter._request_json(access_token="t", url=f"{GRAPH}/z")
