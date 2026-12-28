"""Calls to Microsoft Graph: retries, limits, error mapping, and only to the given host."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

GRAPH_BASE = "https://graph.microsoft.com/v1.0"
DEFAULT_TIMEOUT = 30.0
MAX_PAGE_SIZE = 200
DEFAULT_DOWNLOAD_RETRIES = 2
MAX_LIST_PAGES = 50


class ResyncRequiredError(ConnectorContentError):
    """Graph no longer knows the change position (410)."""


class GraphNotFoundError(ConnectorContentError):
    """The item, site, or group does not exist, or this account may not know of it (404)."""


def _bearer_headers(access_token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/json",
    }


def raise_for_status(response: httpx.Response) -> None:
    raise_for_rate_limit(response.status_code, dict(response.headers))
    if response.status_code == 401:
        raise ConnectorAuthError("Microsoft Graph returned 401: the sign-in is no longer valid")
    if response.status_code == 403:
        # One closed site or file; the sign-in itself still works.
        raise ConnectorPermissionError("Microsoft Graph returned 403: no access to this source")
    if response.status_code == 410:
        raise ResyncRequiredError("Microsoft Graph no longer knows the change position")
    if response.status_code == 404:
        raise GraphNotFoundError("Microsoft Graph could not find the requested item")
    if response.status_code >= 500:
        raise ConnectorProviderUnavailableError(
            f"Microsoft Graph returned {response.status_code}: provider unavailable."
        )
    response.raise_for_status()


class GraphHttp:
    def __init__(
        self,
        *,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_DOWNLOAD_RETRIES,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._transport = transport
        self._timeout = timeout
        self._max_retries = max(0, max_retries)

    async def _download_bytes(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
    ) -> bytes:
        response = await self._request_response(
            access_token=access_token,
            url=url,
            params=params,
            follow_redirects=True,
        )
        return response.content

    async def _request_json(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        base: str = GRAPH_BASE,
        body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        response = await self._request_response(
            access_token=access_token,
            url=url,
            params=params,
            headers=headers,
            base=base,
            body=body,
        )
        try:
            data = whole_characters(response.json())
        except ValueError:
            data = None
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Microsoft Graph returned an invalid payload")
        return data

    async def _all_rows(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        base: str = GRAPH_BASE,
    ) -> list[dict[str, Any]]:
        """All pages of a list. A list without an end counts as unreadable, never as complete."""
        rows: list[dict[str, Any]] = []
        for _ in range(MAX_LIST_PAGES):
            data = await self._request_json(
                access_token=access_token, url=url, params=params, headers=headers, base=base
            )
            page = data.get("value")
            if not isinstance(page, list):
                raise ConnectorContentError("Microsoft Graph returned an invalid list")
            rows += [row for row in page if isinstance(row, dict)]
            # SharePoint's own service leaves out the "@".
            following = data.get("@odata.nextLink") or data.get("odata.nextLink")
            if not following:
                return rows
            url, params = str(following), None
        raise ConnectorContentError("Microsoft Graph returned a list without an end")

    async def _request_response(
        self,
        *,
        access_token: str,
        url: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        follow_redirects: bool = False,
        base: str = GRAPH_BASE,
        body: dict[str, Any] | None = None,
    ) -> httpx.Response:
        """``base``: the only place the token may go to. ``body``: a POST that changes nothing."""
        if not url.startswith(f"{base}/"):
            raise ConnectorContentError("Microsoft Graph returned a link to another host")
        attempt = 0
        while True:
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout, transport=self._transport
                ) as client:
                    sent = {**_bearer_headers(access_token), **(headers or {})}
                    if body is not None:
                        response = await client.post(url, json=body, headers=sent)
                    else:
                        response = await client.get(
                            url, params=params, headers=sent, follow_redirects=follow_redirects
                        )
                raise_for_status(response)
                return response
            except (httpx.TransportError, httpx.HTTPStatusError):
                if attempt >= self._max_retries:
                    raise ConnectorProviderUnavailableError(
                        "Microsoft Graph request failed"
                    ) from None  # The cause names the address, and so the item.
            except ConnectorProviderUnavailableError:
                if attempt >= self._max_retries:
                    raise
            await asyncio.sleep(min(2**attempt, 4))
            attempt += 1
