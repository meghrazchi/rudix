"""Azure DevOps REST calls: two fixed hosts, bounded answers, errors of the connector contract.

The token goes to ``dev.azure.com`` and, for the list of organizations, to
``app.vssps.visualstudio.com``. Redirects are never followed. Addresses in answers are not used:
every path is built here from checked parts. The only two POST calls are queries.

Azure DevOps asks callers to slow down with ``Retry-After`` on successful answers too. Such an
answer is kept, the running page ends early (``must_pause``), and the next call to the connector
waits.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Mapping
from types import TracebackType
from typing import Any
from urllib.parse import quote

import httpx

from app.domains.connectors.providers.azure_devops.config import ProjectRef
from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.rate_limits import parse_retry_after
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

API_HOST = "dev.azure.com"
ACCOUNT_HOST = "app.vssps.visualstudio.com"
API_VERSION = "7.1"
COMMENTS_VERSION = "7.1-preview.4"
MAX_JSON_BYTES = 50 * 1024 * 1024
MAX_ERROR_BYTES = 64 * 1024
DEFAULT_WAIT = 60
MAX_RESET_WAIT = 300  # the limit looks at the last five minutes
SHORT_WAIT = 5
_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
_PAUSE = "pause_until"
Params = Mapping[str, str | int]


class AzureNotFoundError(ConnectorPermissionError):
    """404: deleted, or hidden from the signed-in person. ``kind`` is Microsoft's error name."""

    def __init__(self, message: str, kind: str = "") -> None:
        super().__init__(message)
        self.kind = kind


def as_object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConnectorContentError("Azure DevOps sent an answer without the expected fields")
    return value


def as_rows(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not all(isinstance(row, dict) for row in value):
        raise ConnectorContentError("Azure DevOps sent a list page without a list")
    return value


def api_path(*segments: str) -> str:
    """A path from raw segments; none of them can add a level or leave the path."""
    if any(segment in {"", ".", ".."} for segment in segments):
        raise ConnectorContentError("Azure DevOps path is not valid")
    return "/" + "/".join(quote(segment, safe="") for segment in segments)


def _error_kind(body: bytes) -> str:
    try:
        data = read_json(body)
    except ValueError:
        return ""
    return str(data.get("typeKey") or "") if isinstance(data, dict) else ""


def _blocked_wait(headers: httpx.Headers) -> int:
    if headers.get("retry-after"):
        return parse_retry_after(headers, default_seconds=DEFAULT_WAIT)
    try:
        left = math.ceil(float(headers.get("x-ratelimit-reset", "")) - time.time())
    except (ValueError, OverflowError):
        return DEFAULT_WAIT
    return max(1, min(left, MAX_RESET_WAIT))


def _raise_for_status(status: int, headers: httpx.Headers, body: bytes) -> None:
    if status == 200:
        return
    if status == 429:
        raise ConnectorRateLimitError(
            "Azure DevOps rate limit reached", retry_after_seconds=_blocked_wait(headers)
        )
    # Without a valid token some addresses answer with the sign-in page (203) or lead to it (302).
    if status in {203, 302, 401}:
        raise ConnectorAuthError("Azure DevOps rejected the sign-in; connect again")
    if status == 403:
        raise ConnectorPermissionError("Azure DevOps denied access to a part of a chosen project")
    if status == 404:
        raise AzureNotFoundError(
            "Azure DevOps did not find a chosen project or a part of it, or may not show it",
            _error_kind(body),
        )
    if status in {408, 425} or status >= 500:
        raise ConnectorProviderUnavailableError(f"Azure DevOps is unavailable (status {status})")
    raise ConnectorContentError(f"Azure DevOps answered with status {status}")


class AzureDevOpsClient:
    def __init__(
        self,
        credential: dict[str, Any],
        *,
        pauses: ScopedMemory[float],
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        token = str(credential.get("access_token") or "").strip()
        if not token:
            raise ConnectorAuthError("Azure DevOps connection has no access token; connect again")
        self._credential = credential
        self._pauses = pauses
        self.calls = 0
        self.must_pause = False
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=_TIMEOUT,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {token}", "User-Agent": "knowledge-connector"},
        )

    async def __aenter__(self) -> AzureDevOpsClient:
        try:
            await self._wait_for_pause()
        except BaseException:
            await self._http.aclose()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def _wait_for_pause(self) -> None:
        until = self._pauses.get(self._credential, _PAUSE)
        left = (until or 0) - asyncio.get_running_loop().time()
        if until is None or left <= 0:
            return
        if left > SHORT_WAIT:
            raise ConnectorRateLimitError(
                "Azure DevOps asked to slow down", retry_after_seconds=math.ceil(left)
            )
        await asyncio.sleep(left)

    def _note_pause(self, headers: httpx.Headers) -> None:
        if headers.get("retry-after"):
            wait = parse_retry_after(headers, default_seconds=DEFAULT_WAIT)
            until = asyncio.get_running_loop().time() + wait
            self._pauses.put(self._credential, _PAUSE, until)
            self.must_pause = True

    async def _send(
        self,
        method: str,
        host: str,
        path: str,
        params: Params,
        *,
        body: dict[str, Any] | None = None,
        accept: str = "application/json",
        max_bytes: int,
    ) -> tuple[httpx.Headers, bytes]:
        self.calls += 1
        content = bytearray()
        try:
            async with self._http.stream(
                method,
                f"https://{host}{path}",
                params={"api-version": API_VERSION, **params},
                json=body,
                headers={"Accept": accept},
            ) as response:
                limit = max_bytes if response.status_code == 200 else MAX_ERROR_BYTES
                async for chunk in response.aiter_bytes():
                    content += chunk
                    if len(content) > limit:
                        if response.status_code != 200:
                            break
                        raise ConnectorContentError("Azure DevOps answer is larger than the limit")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Azure DevOps could not be reached ({type(exc).__name__})"
            ) from None
        _raise_for_status(response.status_code, response.headers, bytes(content))
        self._note_pause(response.headers)
        return response.headers, bytes(content)

    async def _json(
        self,
        method: str,
        host: str,
        path: str,
        params: Params | None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        _, content = await self._send(
            method, host, path, params or {}, body=body, max_bytes=MAX_JSON_BYTES
        )
        try:
            return read_json(content)
        except ValueError:
            raise ConnectorProviderUnavailableError(
                "Azure DevOps sent an unreadable answer"
            ) from None

    async def get(self, organization: str, *segments: str, params: Params | None = None) -> Any:
        return await self._json("GET", API_HOST, api_path(organization, *segments), params)

    async def get_rows(
        self, organization: str, *segments: str, params: Params | None = None
    ) -> list[dict[str, Any]]:
        data = await self.get(organization, *segments, params=params)
        return as_rows(as_object(data).get("value"))

    async def get_account(self, *segments: str, params: Params | None = None) -> dict[str, Any]:
        """Calls about the signed-in person, outside of any organization."""
        return as_object(await self._json("GET", ACCOUNT_HOST, api_path(*segments), params))

    async def get_file(
        self, project: ProjectRef, *segments: str, params: Params, max_bytes: int
    ) -> bytes:
        headers, content = await self._send(
            "GET",
            API_HOST,
            api_path(project.organization, project.project_id, *segments),
            params,
            accept="application/octet-stream",
            max_bytes=max_bytes,
        )
        if "html" in headers.get("content-type", "").lower():
            raise ConnectorProviderUnavailableError("Azure DevOps sent a web page, not the file")
        return content

    async def query_work_items(self, project: ProjectRef, query: str, *, top: int) -> list[Any]:
        """Runs a query; it is a POST that changes nothing."""
        path = api_path(project.organization, project.project_id, "_apis", "wit", "wiql")
        params: Params = {"$top": top, "timePrecision": "true"}
        data = await self._json("POST", API_HOST, path, params, {"query": query})
        rows = as_object(data).get("workItems")
        return [row.get("id") for row in as_rows(rows)]

    async def read_work_items(self, project: ProjectRef, ids: list[int]) -> list[dict[str, Any]]:
        """The items that still exist, with all their fields; also a POST that only reads."""
        path = api_path(project.organization, project.project_id, "_apis", "wit", "workitemsbatch")
        data = await self._json("POST", API_HOST, path, {}, {"ids": ids, "errorPolicy": "omit"})
        rows = as_object(data).get("value")
        if not isinstance(rows, list):
            raise ConnectorContentError("Azure DevOps sent a list page without a list")
        return as_rows([row for row in rows if row is not None])
