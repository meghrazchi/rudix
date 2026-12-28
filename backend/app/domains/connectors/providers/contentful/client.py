"""Calls to the Contentful Delivery API: one fixed host per data region, reads only.

The key goes to the API host only. Files are read without it, from the listed file hosts.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from app.domains.connectors.providers.contentful.config import API_HOSTS, FILE_HOSTS, Account
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

TIMEOUT_SECONDS = 60.0
# Contentful itself sends at most 7 MB.
MAX_ANSWER_BYTES = 16 * 1024 * 1024
_RESET = "X-Contentful-RateLimit-Reset"


class ContentfulRefusedError(ConnectorContentError):
    """Contentful did not accept the request, or does not know what it names."""


class ContentfulTooLargeError(ContentfulRefusedError):
    """One answer would be larger than Contentful or Rudix allows."""


class ContentfulClient:
    def __init__(self, http: httpx.AsyncClient, account: Account) -> None:
        self._http = http
        self.account = account

    async def get(self, path: str, query: Mapping[str, str] | None = None) -> dict[str, Any]:
        account = self.account
        url = (
            f"https://{API_HOSTS[account.region]}/spaces/{account.space}"
            f"/environments/{account.environment}/{path}"
        )
        headers = {"Authorization": f"Bearer {account.token}"}
        body = bytearray()
        try:
            async with self._http.stream(
                "GET", url, headers=headers, params=dict(query or {})
            ) as response:
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_ANSWER_BYTES:
                        raise ContentfulTooLargeError("The answer of Contentful is too large.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Contentful could not be reached.") from exc
        try:
            # Decimal numbers stay text, so that no digit is lost.
            answer = read_json(body, parse_float=str)
        except ValueError:
            answer = None
        _check(response, answer)
        if not isinstance(answer, dict):
            raise ConnectorProviderUnavailableError("Contentful sent an unreadable answer.")
        return answer

    async def download(self, url: str, max_bytes: int) -> bytes | None:
        """The bytes of a file, or None when it is larger than ``max_bytes``."""
        if file_url(url, self.account.region) != url:
            raise ConnectorContentError("Contentful named an unexpected address for a file.")
        body = bytearray()
        try:
            async with self._http.stream("GET", url) as response:
                status = response.status_code
                if status == 429 or status >= 500:
                    raise ConnectorProviderUnavailableError("Contentful cannot send files now.")
                if status != 200:
                    raise ConnectorContentError("The Contentful file cannot be read.")
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Contentful could not be reached.") from exc
        return bytes(body)


def file_url(value: object, region: str) -> str | None:
    """The https address of a file on a listed host, else None. Contentful writes ``//host``."""
    if not isinstance(value, str):
        return None
    url = f"https:{value}" if value.startswith("//") else value
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    good = (
        parts.scheme == "https"
        and port is None
        and parts.username is None
        and parts.netloc in FILE_HOSTS[region]
    )
    return url if good else None


def query_value(address: object, name: str) -> str | None:
    """One parameter of a next address. The address itself is never followed."""
    if not isinstance(address, str):
        return None
    try:
        found = parse_qs(urlsplit(address).query).get(name)
    except ValueError:
        return None
    return found[0] if found else None


def _check(response: httpx.Response, answer: Any) -> None:
    status = response.status_code
    if status == 200:
        return
    if status == 429:
        wait = str(response.headers.get(_RESET) or "")
        raise ConnectorRateLimitError(
            "The call limit of Contentful is reached.",
            retry_after_seconds=max(1, int(wait))
            if wait.isdigit()
            else parse_retry_after(response.headers, default_seconds=2),
        )
    if status == 401:
        raise ConnectorAuthError("Contentful refused the access token. Connect again.")
    if status == 403:
        raise ConnectorPermissionError(
            "Contentful denied access. Check that the key may read this environment."
        )
    if status == 404:
        raise ConnectorPermissionError(
            "Contentful does not know this space or environment, or the key may not read it."
        )
    if status >= 500 or status == 408 or status < 400:
        raise ConnectorProviderUnavailableError("Contentful is not available now.")
    message = str(answer.get("message") if isinstance(answer, dict) else "")
    if "response size too big" in message.lower():
        raise ContentfulTooLargeError("The answer of Contentful is too large.")
    raise ContentfulRefusedError("Contentful did not accept the request.")


@asynccontextmanager
async def contentful_client(
    account: Account, transport: httpx.AsyncBaseTransport | None = None
) -> AsyncIterator[ContentfulClient]:
    async with httpx.AsyncClient(
        timeout=TIMEOUT_SECONDS, transport=transport, follow_redirects=False
    ) as http:
        yield ContentfulClient(http, account)
