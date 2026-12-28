"""HTTP calls to the Notion API: version header, short retries, limits, and error mapping."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import parse_retry_after, raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_NOTION_API_BASE = "https://api.notion.com/v1"
_NOTION_VERSION = "2022-06-28"
DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 2
MAX_PAGE_SIZE = 100


class NotionNotFoundError(ConnectorContentError):
    """The entry does not exist or is not shared with Rudix."""


def _auth_headers(access_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Notion-Version": _NOTION_VERSION,
        "Content-Type": "application/json",
    }


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    raise_for_rate_limit(status, dict(response.headers))
    if status == 529:
        # Overloaded: Notion asks to treat it like 429.
        seconds = parse_retry_after(dict(response.headers))
        raise ConnectorRateLimitError("Notion is overloaded.", retry_after_seconds=seconds)
    if status == 401:
        raise ConnectorAuthError("Notion API returned 401: the credential is no longer valid.")
    if status == 403:
        # A missing capability, such as reading comments; the sign-in itself still works.
        raise ConnectorPermissionError("Notion API returned 403: this is not shared with Rudix.")
    if status == 404:
        raise NotionNotFoundError("Notion API could not find the requested resource")
    if status >= 500:
        raise ConnectorProviderUnavailableError(
            f"Notion API returned {status}: provider unavailable."
        )
    raise ConnectorContentError(f"Notion API did not accept the request (HTTP {status}).")


class NotionHttp:
    def __init__(
        self, *, timeout: float = DEFAULT_TIMEOUT, max_retries: int = DEFAULT_RETRIES
    ) -> None:
        self._timeout = timeout
        self._max_retries = max(0, max_retries)

    async def _post_json(
        self, *, access_token: str, path: str, body: dict[str, Any]
    ) -> dict[str, Any]:
        return await self._call("POST", access_token, path, json=body)

    async def _get_json(
        self, *, access_token: str, path: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        return await self._call("GET", access_token, path, params=params)

    async def _call(
        self, method: str, access_token: str, path: str, **kwargs: Any
    ) -> dict[str, Any]:
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(timeout=self._timeout) as client:
                    send = client.post if method == "POST" else client.get
                    response = await send(
                        f"{_NOTION_API_BASE}{path}",
                        headers=_auth_headers(access_token),
                        **kwargs,
                    )
                _raise_for_status(response)
                return _payload(response)
            except (httpx.TransportError, ConnectorProviderUnavailableError) as exc:
                if attempt == self._max_retries:
                    if isinstance(exc, ConnectorProviderUnavailableError):
                        raise
                    raise ConnectorProviderUnavailableError(
                        f"Notion could not be reached ({type(exc).__name__})."
                    ) from exc
                await asyncio.sleep(min(2**attempt, 4))
        raise AssertionError("unreachable")  # pragma: no cover

    async def _all_results(
        self, *, access_token: str, path: str, params: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Every entry of a list that is read with GET."""
        found: list[dict[str, Any]] = []
        cursor: str | None = None
        while True:
            more = {"start_cursor": cursor} if cursor else {}
            data = await self._get_json(
                access_token=access_token, path=path, params={**params, **more}
            )
            found += results_of(data)
            following = following_of(data, cursor)
            if following is None:
                return found
            cursor = following

    async def _download_bytes(self, url: str) -> bytes:
        for attempt in range(self._max_retries + 1):
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, follow_redirects=True
                ) as client:
                    response = await client.get(url)
                raise_for_rate_limit(response.status_code, dict(response.headers))
                response.raise_for_status()
                return response.content
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt < self._max_retries:
                    await asyncio.sleep(min(2**attempt, 4))
        raise ConnectorProviderUnavailableError("Notion file download failed")


def _payload(response: httpx.Response) -> dict[str, Any]:
    try:
        data = whole_characters(response.json())
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ConnectorProviderUnavailableError("Notion API returned an invalid payload")
    return data


def results_of(data: dict[str, Any]) -> list[dict[str, Any]]:
    results = data.get("results")
    if not isinstance(results, list):
        raise ConnectorProviderUnavailableError("Notion API returned an invalid list")
    return [entry for entry in results if isinstance(entry, dict) and entry.get("id")]


def following_of(data: dict[str, Any], asked: str | None) -> str | None:
    """The cursor of the next page, None at the end of the list."""
    if not data.get("has_more"):
        return None
    following = data.get("next_cursor")
    if not following or following == asked:
        raise ConnectorProviderUnavailableError("Notion API sent no usable next page")
    return str(following)
