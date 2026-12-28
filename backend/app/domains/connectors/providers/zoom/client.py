"""Zoom HTTP calls: fixed hosts, error mapping, size limits.

The token goes to ``api.zoom.us`` and, for a transcript, to hosts below ``zoom.us``. Zoom
redirects downloads between its own hosts and wants the token again there.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from types import TracebackType
from typing import Any
from urllib.parse import quote

import httpx

from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_BASE = "https://api.zoom.us/v2"
_TIMEOUT = 30.0
_MAX_REDIRECTS = 4
_REDIRECTS = frozenset({301, 302, 303, 307, 308})
# Error codes in the body; the HTTP status that comes with them varies.
_BAD_TOKEN = frozenset({124, 4700})
_MISSING_SCOPE = frozenset({104, 4711})
_BAD_REQUEST = 300


class ZoomRefusedError(ConnectorPermissionError):
    """Zoom refused one request for a reason that is not the sign-in."""

    def __init__(self, status: int, code: int | None) -> None:
        super().__init__("Zoom refused to show the recordings of the connected person.")
        self.status = status
        self.code = code

    @property
    def is_bad_request(self) -> bool:
        """Also what Zoom answers to a page token that is older than 15 minutes."""
        return self.status == 400 and self.code == _BAD_REQUEST


class ZoomClient:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._headers = {"Authorization": f"Bearer {token}"}
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, transport=transport, follow_redirects=False
        )

    async def __aenter__(self) -> ZoomClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def me(self) -> dict[str, Any]:
        return await self._get("/users/me")

    async def recordings(
        self, *, first_day: str, last_day: str, page_size: int, token: str | None
    ) -> dict[str, Any]:
        """One page of the cloud recordings of the connected person."""
        params = {
            "from": first_day,
            "to": last_day,
            "page_size": str(page_size),
            # Without this Zoom adds private "My Notes" recordings.
            "recording_source_type": "cloud_recording_only",
        }
        if token:
            params["next_page_token"] = token
        return await self._get("/users/me/recordings", params)

    async def meeting_recordings(self, uuid: str) -> dict[str, Any]:
        return await self._get(f"/meetings/{encode_uuid(uuid)}/recordings")

    async def _get(self, path: str, params: Mapping[str, str] | None = None) -> dict[str, Any]:
        try:
            response = await self._http.get(API_BASE + path, params=params, headers=self._headers)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Zoom is unreachable.") from exc
        _raise_for_status(response)
        try:
            data = whole_characters(response.json())
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Zoom sent an unreadable answer.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Zoom sent an unexpected answer.")
        return data

    async def download(self, address: str, max_bytes: int) -> bytes:
        """A transcript file. Its address must be, and stay, at Zoom."""
        url = _zoom_url(address)
        for _ in range(_MAX_REDIRECTS + 1):
            try:
                async with self._http.stream("GET", url, headers=self._headers) as response:
                    if response.status_code == 200:
                        return await _read(response, max_bytes)
                    await response.aread()
            except httpx.HTTPError as exc:
                raise ConnectorProviderUnavailableError("Zoom is unreachable.") from exc
            if response.status_code not in _REDIRECTS:
                _raise_for_file(response)
            url = _zoom_url(response.headers.get("location", ""), base=url)
        raise ConnectorContentError("The Zoom transcript is redirected without end.")


def encode_uuid(uuid: str) -> str:
    """Zoom wants an id that starts with ``/`` or contains ``//`` encoded twice."""
    once = quote(uuid, safe="")
    return quote(once, safe="") if uuid.startswith("/") or "//" in uuid else once


def _zoom_url(address: str, *, base: httpx.URL | None = None) -> httpx.URL:
    try:
        url = base.join(address) if base is not None and address else httpx.URL(address)
    except (httpx.InvalidURL, ValueError) as exc:
        raise ConnectorContentError("The Zoom transcript has no usable address.") from exc
    at_zoom = url.host == "zoom.us" or url.host.endswith(".zoom.us")
    if url.scheme != "https" or not at_zoom or url.port is not None or url.userinfo:
        raise ConnectorContentError("The Zoom transcript is not stored at Zoom.")
    return url


async def _read(response: httpx.Response, max_bytes: int) -> bytes:
    body = bytearray()
    async for chunk in response.aiter_bytes():
        body.extend(chunk)
        if len(body) > max_bytes:
            raise ConnectorContentError("The Zoom transcript is too large.")
    return bytes(body)


def _error_code(response: httpx.Response) -> int | None:
    try:
        data = whole_characters(response.json())
    except ValueError:
        return None
    code = data.get("code") if isinstance(data, dict) else None
    return code if isinstance(code, int) else None


def _raise_if_busy(response: httpx.Response) -> None:
    status = response.status_code
    if status == 429:
        raise ConnectorRateLimitError(
            "Zoom asks to wait before the next request.",
            retry_after_seconds=_wait_seconds(response.headers),
        )
    if status >= 500 or status in (408, 425):
        raise ConnectorProviderUnavailableError(f"Zoom answered with status {status}.")


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    _raise_if_busy(response)
    if status < 400:
        raise ConnectorProviderUnavailableError(f"Zoom answered with status {status}.")
    code = _error_code(response)
    if code in _MISSING_SCOPE:
        raise ConnectorPermissionError("The Zoom app lacks a scope. Add it and connect again.")
    if status == 401 or code in _BAD_TOKEN:
        raise ConnectorAuthError("Zoom access is invalid or was revoked. Connect again.")
    raise ZoomRefusedError(status, code)


def _raise_for_file(response: httpx.Response) -> None:
    """The API took the same token a moment ago, so a refusal is about this one file."""
    _raise_if_busy(response)
    raise ConnectorContentError("Zoom does not hand out this transcript.")


def _wait_seconds(headers: httpx.Headers) -> int:
    """``Retry-After`` in seconds, or as the ISO time Zoom sends for its daily limit."""
    raw = headers.get("retry-after", "").strip()
    try:
        moment = datetime.fromisoformat(raw) if "T" in raw and "-" in raw else None
    except ValueError:
        moment = None
    if moment is None:
        return parse_retry_after(headers)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return max(1, int((moment - datetime.now(UTC)).total_seconds()))
