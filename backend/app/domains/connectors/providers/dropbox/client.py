"""Dropbox HTTP calls: fixed hosts, error mapping, size limits."""

from __future__ import annotations

import json
from types import TracebackType
from typing import Any

import httpx

from app.domains.connectors.sdk.json_text import read_json, whole_characters
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_BASE = "https://api.dropboxapi.com/2/"
CONTENT_BASE = "https://content.dropboxapi.com/2/"
_TIMEOUT = 30.0


class DropboxApiError(ConnectorPermissionError):
    """An endpoint error (409), or another refusal of one request."""

    def __init__(self, summary: str) -> None:
        super().__init__("Dropbox rejected the request")
        self.summary = summary

    def has(self, tag: str) -> bool:
        # Summaries are tag paths such as "path/not_found/..".
        return tag in self.summary.split("/")


class DropboxClient:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._token = token
        # Set for team-linked tokens and team spaces.
        self.select_user: str | None = None
        self.path_root: str | None = None
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT, transport=transport, follow_redirects=False
        )

    async def __aenter__(self) -> DropboxClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    def _headers(self, *, as_user: bool = True) -> dict[str, str]:
        headers = {"Authorization": f"Bearer {self._token}"}
        if as_user and self.select_user:
            headers["Dropbox-API-Select-User"] = self.select_user
        if as_user and self.path_root:
            headers["Dropbox-API-Path-Root"] = json.dumps({".tag": "root", "root": self.path_root})
        return headers

    async def rpc(
        self, route: str, argument: dict[str, Any] | None, *, as_user: bool = True
    ) -> dict[str, Any]:
        """One RPC call. ``as_user=False`` for team endpoints."""
        return _json_object(await self._post(route, argument, as_user=as_user))

    async def rpc_list(self, route: str, argument: dict[str, Any]) -> list[dict[str, Any]]:
        """For the few routes that answer with a list."""
        content = await self._post(route, argument, as_user=True)
        try:
            data = read_json(content)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Dropbox sent an unreadable answer") from exc
        if not isinstance(data, list):
            raise ConnectorProviderUnavailableError("Dropbox sent an unexpected answer")
        return data

    async def _post(self, route: str, argument: dict[str, Any] | None, *, as_user: bool) -> bytes:
        headers = {**self._headers(as_user=as_user), "Content-Type": "application/json"}
        try:
            response = await self._http.post(
                API_BASE + route, headers=headers, content=json.dumps(argument)
            )
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Dropbox is unreachable") from exc
        _raise_for_status(response)
        return response.content

    async def download(self, file_id: str, max_bytes: int) -> tuple[bytes, str] | None:
        """``(content, file name)``, or None when the file is larger than ``max_bytes``."""
        headers = {**self._headers(), "Dropbox-API-Arg": json.dumps({"path": file_id})}
        try:
            async with self._http.stream(
                "POST", CONTENT_BASE + "files/download", headers=headers
            ) as response:
                if response.status_code != 200:
                    await response.aread()
                    _raise_for_status(response)
                metadata = _json_object(response.headers.get("Dropbox-API-Result", "").encode())
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return None
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Dropbox is unreachable") from exc
        except DropboxApiError as exc:
            raise ConnectorContentError("Dropbox file cannot be read") from exc
        return bytes(body), str(metadata.get("name") or "")


def _json_object(content: bytes) -> dict[str, Any]:
    try:
        data = read_json(content)
    except ValueError as exc:
        raise ConnectorProviderUnavailableError("Dropbox sent an unreadable answer") from exc
    if not isinstance(data, dict):
        raise ConnectorProviderUnavailableError("Dropbox sent an unexpected answer")
    return data


def _error_body(response: httpx.Response) -> tuple[str, dict[str, Any]]:
    try:
        data = whole_characters(response.json())
    except ValueError:
        return "", {}
    if not isinstance(data, dict):
        return "", {}
    error = data.get("error")
    return str(data.get("error_summary") or ""), error if isinstance(error, dict) else {}


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    summary, error = _error_body(response)
    if status == 429:
        seconds = error.get("retry_after")
        default = seconds if isinstance(seconds, int) else 60
        raise ConnectorRateLimitError(
            "Dropbox rate limit reached",
            retry_after_seconds=parse_retry_after(response.headers, default_seconds=default),
        )
    if status == 401:
        if "missing_scope" in summary or error.get(".tag") == "missing_scope":
            raise ConnectorPermissionError("Dropbox permission scope is missing")
        raise ConnectorAuthError("Dropbox access is invalid or revoked; connect again")
    if status == 403:
        raise ConnectorPermissionError("Dropbox denied access")
    # 422 is a stale path root; the next attempt reads the root again.
    if status >= 500 or status == 422 or 300 <= status < 400:
        raise ConnectorProviderUnavailableError(f"Dropbox answered with status {status}")
    raise DropboxApiError(summary)
