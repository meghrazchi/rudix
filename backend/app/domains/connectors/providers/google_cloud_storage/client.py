"""Google Cloud Storage HTTP calls: one fixed host, error mapping, size limits."""

from __future__ import annotations

from types import TracebackType
from typing import Any
from urllib.parse import quote

import httpx

from app.domains.connectors.providers.google_cloud_storage.config import is_bucket_name
from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

HOST = "https://storage.googleapis.com"
MAX_RESULTS = 1000
_TIMEOUT = 30.0
# Google documents no wait time for a limit, only to wait longer and longer.
_DEFAULT_WAIT = 30
_OBJECT = "name,generation,size,md5Hash,crc32c,updated,customerEncryption"
_LIMIT_REASONS = frozenset({"rateLimitExceeded", "userRateLimitExceeded", "quotaExceeded"})


class StorageClient:
    def __init__(self, token: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not token:
            raise ConnectorAuthError("Google Cloud Storage is not connected")
        self._http = httpx.AsyncClient(
            timeout=_TIMEOUT,
            transport=transport,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {token}"},
        )

    async def __aenter__(self) -> StorageClient:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def list_objects(
        self, bucket: str, *, prefix: str = "", limit: int = MAX_RESULTS, token: str | None = None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """Live objects in the order of their names, and the token of the next page."""
        params = {
            "maxResults": str(min(max(limit, 1), MAX_RESULTS)),
            "fields": f"kind,nextPageToken,items({_OBJECT})",
        }
        if prefix:
            params["prefix"] = prefix
        return await self._page(f"{_bucket_path(bucket)}/o", params, token, "storage#objects")

    async def list_buckets(
        self, project: str, *, limit: int, token: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        params = {
            "project": project,
            "maxResults": str(min(max(limit, 1), MAX_RESULTS)),
            "fields": "kind,nextPageToken,items(name)",
        }
        return await self._page("/storage/v1/b", params, token, "storage#buckets")

    async def _page(
        self, path: str, params: dict[str, str], token: str | None, kind: str
    ) -> tuple[list[dict[str, Any]], str | None]:
        if token:
            params["pageToken"] = token
        try:
            response = await self._http.get(HOST + path, params=params)
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Google Cloud Storage is unreachable") from exc
        _raise_for_status(response)
        try:
            data = whole_characters(response.json())
        except ValueError:
            data = None
        # An empty list has no "items", so "kind" is what tells it from a broken answer.
        if not isinstance(data, dict) or data.get("kind") != kind:
            raise ConnectorProviderUnavailableError(
                "Google Cloud Storage sent an unreadable answer"
            )
        return data.get("items") or [], str(data.get("nextPageToken") or "") or None

    async def download(self, bucket: str, name: str, max_bytes: int) -> bytes | None:
        """The content, or None when it is larger than ``max_bytes`` (after unpacking gzip)."""
        url = f"{HOST}/download{_bucket_path(bucket)}/o/{quote(name, safe='')}"
        body = bytearray()
        try:
            async with self._http.stream("GET", url, params={"alt": "media"}) as response:
                if response.status_code != 200:
                    await response.aread()
                    _raise_for_status(response)
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        return None
        except httpx.DecodingError as exc:
            raise ConnectorContentError("The file is not packed as it says") from exc
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError("Google Cloud Storage is unreachable") from exc
        except ConnectorPermissionError as exc:
            # Deleted since it was listed, or closed on its own.
            raise ConnectorContentError("The file cannot be read") from exc
        return bytes(body)


def _bucket_path(bucket: str) -> str:
    if not is_bucket_name(bucket):
        raise ConnectorPermissionError("The Google Cloud Storage bucket name is not valid")
    return f"/storage/v1/b/{bucket}"


def _reasons(response: httpx.Response) -> set[str]:
    try:
        # "usageLimits.rateLimitExceeded" is written with and without its domain.
        return {
            str(entry["reason"]).rpartition(".")[2]
            for entry in whole_characters(response.json())["error"]["errors"]
        }
    except (ValueError, KeyError, TypeError):
        return set()


def _raise_for_status(response: httpx.Response) -> None:
    status = response.status_code
    if status == 200:
        return
    reasons = _reasons(response)
    if status == 429 or (status == 403 and reasons & _LIMIT_REASONS):
        raise ConnectorRateLimitError(
            "Google Cloud Storage rate limit reached",
            retry_after_seconds=parse_retry_after(response.headers, default_seconds=_DEFAULT_WAIT),
        )
    if status == 401:
        raise ConnectorAuthError("Google Cloud Storage access is invalid or revoked; connect again")
    if status == 403:
        if "insufficient_scope" in response.headers.get("WWW-Authenticate", ""):
            raise ConnectorAuthError(
                "The sign-in does not include reading Google Cloud Storage; connect again"
            )
        raise ConnectorPermissionError(
            "Google Cloud Storage denied access; the account needs the role Storage Object Viewer"
        )
    if status == 404:
        raise ConnectorPermissionError("The Google Cloud Storage bucket was not found")
    if "userProjectMissing" in reasons:
        raise ConnectorPermissionError("Buckets that bill the reader cannot be synced")
    if status >= 500 or status == 408 or 300 <= status < 400:
        raise ConnectorProviderUnavailableError(
            f"Google Cloud Storage answered with status {status}"
        )
    raise ConnectorContentError(f"Google Cloud Storage refused the request (HTTP {status})")
