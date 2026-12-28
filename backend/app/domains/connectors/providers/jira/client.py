"""HTTP calls to Jira Cloud: one fixed host, paging, limits, and error mapping."""

from __future__ import annotations

from types import TracebackType
from typing import Any, Self

import httpx

from app.domains.connectors.sdk.json_text import read_json
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

API_ROOT = "https://api.atlassian.com/ex/jira"
TIMEOUT_SECONDS = 30.0
MAX_JSON_BYTES = 50 * 1024 * 1024
MAX_PAGES = 2000


class JiraNotFoundError(ConnectorContentError):
    """Jira returned 404: gone, or not visible to the signed-in account."""


class JiraClient:
    """Calls for one site. Redirects and links in answers are never followed."""

    def __init__(
        self,
        cloud_id: str,
        access_token: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        if not access_token:
            raise ConnectorAuthError("The Jira sign-in has no access token. Connect Jira again.")
        self._root = f"{API_ROOT}/{cloud_id}/rest/api/3/"
        self._http = httpx.AsyncClient(
            transport=transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"},
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self._http.aclose()

    async def _send(
        self,
        method: str,
        path: str,
        *,
        max_bytes: int,
        params: dict[str, Any] | None = None,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> bytes:
        try:
            async with self._http.stream(
                method, self._root + path, params=params, json=body, headers=headers
            ) as response:
                content = bytearray()
                async for chunk in response.aiter_bytes():
                    content += chunk
                    if len(content) > max_bytes:
                        raise ConnectorContentError("Jira sent more data than allowed.")
        except httpx.HTTPError as exc:
            raise ConnectorProviderUnavailableError(
                f"Jira could not be reached ({type(exc).__name__})."
            ) from exc
        _raise_for_status(response, bytes(content))
        return bytes(content)

    async def _json(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        content = await self._send(method, path, max_bytes=MAX_JSON_BYTES, **kwargs)
        try:
            data = read_json(content)
        except ValueError as exc:
            raise ConnectorProviderUnavailableError("Jira sent an unreadable answer.") from exc
        if not isinstance(data, dict):
            raise ConnectorProviderUnavailableError("Jira sent an unexpected answer.")
        return data

    async def get(self, path: str, **params: Any) -> dict[str, Any]:
        return await self._json("GET", path, params=params)

    async def pages(self, path: str, *, key: str, size: int, **params: Any) -> list[dict[str, Any]]:
        """All entries of a ``startAt`` list. ``nextPage`` links are ignored."""
        entries: list[dict[str, Any]] = []
        start = 0
        for _ in range(MAX_PAGES):
            data = await self.get(path, startAt=start, maxResults=size, **params)
            page, total, last = data.get(key), data.get("total"), data.get("isLast")
            if not isinstance(page, list) or (not isinstance(last, bool) and total is None):
                raise ConnectorProviderUnavailableError("Jira left out a needed field of a list.")
            entries += [entry for entry in page if isinstance(entry, dict)]
            start += len(page)
            if not isinstance(last, bool):
                last = not page or start >= int(total or 0)
            if last:
                return entries
            if not page:
                raise ConnectorProviderUnavailableError("A Jira list stopped before its end.")
        raise ConnectorProviderUnavailableError("A Jira list has too many pages.")

    async def search(
        self, *, jql: str, fields: list[str], size: int, token: str | None
    ) -> tuple[list[dict[str, Any]], str | None]:
        """One page of issues and the token of the next one, None on the last page."""
        body: dict[str, Any] = {"jql": jql, "fields": fields, "maxResults": size}
        if token:
            body["nextPageToken"] = token
        data = await self._json("POST", "search/jql", body=body)
        issues, following = data.get("issues"), data.get("nextPageToken")
        if not isinstance(issues, list) or not all(isinstance(issue, dict) for issue in issues):
            raise ConnectorProviderUnavailableError("Jira left out the issues of a page.")
        if data.get("warnings"):
            # For example a cut-off result: a full pass would then delete what is missing.
            raise ConnectorProviderUnavailableError("Jira reported an incomplete search.")
        if following is not None and (not isinstance(following, str) or not following):
            raise ConnectorProviderUnavailableError("Jira sent an unusable page token.")
        if following is None and data.get("isLast") is False:
            raise ConnectorProviderUnavailableError("Jira left out the token of the next page.")
        return issues, following

    async def download(self, path: str, *, max_bytes: int, **params: Any) -> bytes:
        return await self._send(
            "GET", path, params=params, max_bytes=max_bytes, headers={"Accept": "*/*"}
        )


def _raise_for_status(response: httpx.Response, content: bytes) -> None:
    status = response.status_code
    if status in (200, 206):
        return
    raise_for_rate_limit(status, dict(response.headers))
    if status == 401 and b"scope does not match" in content[:2000].lower():
        # The token is good, but this call needs a scope that was not approved.
        raise ConnectorPermissionError("The Jira sign-in lacks a scope for this call.")
    if status == 401:
        raise ConnectorAuthError("Jira refused the sign-in. Connect Jira again.")
    if status == 403:
        raise ConnectorPermissionError("Jira denied access.")
    if status == 404:
        raise JiraNotFoundError("Jira did not find the item.")
    if status >= 500:
        raise ConnectorProviderUnavailableError(f"Jira is unavailable (HTTP {status}).")
    raise ConnectorContentError(f"Jira did not accept the request (HTTP {status}).")
