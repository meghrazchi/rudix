"""The calls to Confluence Cloud that tell who may read something, and what can be chosen.

One fixed host. Links in answers are never followed; only the cursor in them is used.
"""

from __future__ import annotations

from collections.abc import Collection
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from app.domains.connectors.sdk.json_text import whole_characters
from app.domains.connectors.sdk.rate_limits import raise_for_rate_limit
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

API_ROOT = "https://api.atlassian.com/ex/confluence"
_MAX_PAGES = 1000
_V1, _V2 = "rest/api", "api/v2"
_SIZE = 200
# What is needed to know the readers of a page. Connections from before this was asked for do not
# have it, and go on without readers.
SPACES_SCOPE = "read:space:confluence"
ACCESS_SCOPES = frozenset(
    {
        SPACES_SCOPE,
        "read:space.permission:confluence",
        "read:content.metadata:confluence",
        "read:folder:confluence",
        "read:user:confluence",
        "read:confluence-groups",
        "read:confluence-user",
    }
)


class ConfluenceNotFoundError(ConnectorContentError):
    """Gone, or not visible to the signed-in account."""


def scopes_of(credential: dict[str, Any]) -> Collection[str]:
    scopes = credential.get("scopes")
    return {str(scope) for scope in scopes} if isinstance(scopes, list) else set()


def tells_readers(credential: dict[str, Any]) -> bool:
    return ACCESS_SCOPES <= set(scopes_of(credential))


def raise_for_status(response: httpx.Response) -> None:
    """Map Confluence HTTP errors to connector error types."""
    status = response.status_code
    if status == 200:
        return
    raise_for_rate_limit(status, dict(response.headers))
    if status == 401 and b"scope does not match" in response.content[:2000].lower():
        # The token is good, but this call needs a scope that was not approved.
        raise ConnectorPermissionError("The Confluence sign-in lacks a scope for this call.")
    if status == 401:
        raise ConnectorAuthError(
            "Confluence returned 401: credential is invalid or has insufficient scope."
        )
    if status == 403:
        raise ConnectorPermissionError("Confluence returned 403: no access to this content.")
    if status == 404:
        raise ConfluenceNotFoundError("Confluence did not find this content.")
    if status >= 500:
        raise ConnectorProviderUnavailableError(
            f"Confluence returned {status}: provider unavailable."
        )
    raise ConnectorContentError(f"Confluence did not accept the request (HTTP {status}).")


def read_object(response: httpx.Response) -> dict[str, Any]:
    try:
        data = whole_characters(response.json())
    except ValueError:
        data = None
    if not isinstance(data, dict):
        raise ConnectorProviderUnavailableError("Confluence sent an unreadable answer.")
    return data


def read_list(data: dict[str, Any], asked: str | None) -> tuple[list[dict[str, Any]], str | None]:
    """The entries of a list and the cursor of its next page."""
    results = data.get("results")
    if not isinstance(results, list):
        raise ConnectorProviderUnavailableError("Confluence sent an unreadable answer.")
    link = (data.get("_links") or {}).get("next")
    following: str | None = None
    if link:
        following = next(iter(parse_qs(urlsplit(str(link)).query).get("cursor", [])), None)
        if following is None or following == asked:
            raise ConnectorProviderUnavailableError("Confluence sent an unusable next page.")
    return [entry for entry in results if isinstance(entry, dict)], following


class ConfluenceClient:
    def __init__(
        self,
        cloud_id: str,
        access_token: str,
        *,
        timeout: float,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.cloud_id = cloud_id
        self._root = f"{API_ROOT}/{cloud_id}/wiki"
        self._headers = {"Authorization": f"Bearer {access_token}", "Accept": "application/json"}
        self._timeout = timeout
        self._transport = transport

    async def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout, transport=self._transport
            ) as client:
                response = await client.request(
                    method, f"{self._root}/{path}", headers=self._headers, **kwargs
                )
        except httpx.TransportError as exc:
            raise ConnectorProviderUnavailableError(
                f"Confluence could not be reached ({type(exc).__name__})."
            ) from exc
        raise_for_status(response)
        return read_object(response)

    async def _listed(
        self, path: str, params: dict[str, Any], cursor: str | None = None
    ) -> tuple[list[dict[str, Any]], str | None]:
        more = {"cursor": cursor} if cursor else {}
        data = await self._call("GET", f"{_V2}/{path}", params={**params, **more})
        return read_list(data, cursor)

    async def _all(self, path: str, **params: Any) -> list[dict[str, Any]]:
        """Every entry of a list of version 2."""
        found: list[dict[str, Any]] = []
        cursor: str | None = None
        for _ in range(_MAX_PAGES):
            rows, cursor = await self._listed(path, {"limit": _SIZE, **params}, cursor)
            found += rows
            if cursor is None:
                return found
        raise ConnectorProviderUnavailableError("A Confluence list has too many pages.")

    async def _counted(self, path: str, **params: Any) -> list[dict[str, Any]]:
        """Every entry of a list of version 1, which goes on by ``start``."""
        found: list[dict[str, Any]] = []
        for _ in range(_MAX_PAGES):
            data = await self._call(
                "GET", f"{_V1}/{path}", params={**params, "start": len(found), "limit": _SIZE}
            )
            rows = data.get("results")
            if not isinstance(rows, list):
                raise ConnectorProviderUnavailableError("Confluence sent an unreadable answer.")
            found += [row if isinstance(row, dict) else {} for row in rows]
            limit = data.get("limit")
            size = limit if isinstance(limit, int) and 0 < limit < _SIZE else _SIZE
            if not rows or (len(rows) < size and not (data.get("_links") or {}).get("next")):
                return found
        raise ConnectorProviderUnavailableError("A Confluence list has too many pages.")

    # -- spaces -----------------------------------------------------------------------------

    async def spaces(
        self, cursor: str | None, size: int
    ) -> tuple[list[dict[str, Any]], str | None]:
        return await self._listed("spaces", {"limit": size, "status": "current"}, cursor)

    async def space_permissions(self, space_id: str) -> list[dict[str, Any]]:
        return await self._all(f"spaces/{space_id}/permissions")

    async def role_assignments(self, space_id: str) -> list[dict[str, Any]]:
        return await self._all(f"spaces/{space_id}/role-assignments")

    async def roles(self) -> list[dict[str, Any]]:
        return await self._all("space-roles")

    async def anonymous_may_enter(self) -> bool:
        """Whether the site as a whole is open to people who are not signed in."""
        user = await self._call("GET", f"{_V1}/user/anonymous", params={"expand": "operations"})
        operations = user.get("operations")
        return any(
            isinstance(entry, dict)
            and (entry.get("operation"), entry.get("targetType")) == ("use", "application")
            for entry in (operations if isinstance(operations, list) else [])
        )

    # -- content ----------------------------------------------------------------------------

    async def ancestors(self, page_id: str) -> list[dict[str, Any]] | None:
        """Everything above a page, or None when that is more than one answer holds."""
        rows, following = await self._listed(f"pages/{page_id}/ancestors", {"limit": 250})
        return rows if following is None else None

    async def folder_state(self, folder_id: str) -> object:
        data = await self._call("GET", f"{_V2}/folders/{folder_id}/restriction-state")
        return data.get("state")

    async def folder_permissions(self, folder_id: str) -> list[dict[str, Any]]:
        return await self._all(f"folders/{folder_id}/permissions", operation="read")

    # -- people -----------------------------------------------------------------------------

    async def groups_with_access(self, kind: str) -> list[dict[str, Any]]:
        return await self._counted("group", accessType=kind)

    async def members(self, group_id: str) -> list[dict[str, Any]]:
        return await self._counted(f"group/{group_id}/membersByGroupId")

    async def users(self, account_ids: list[str]) -> list[dict[str, Any]]:
        data = await self._call("POST", f"{_V2}/users-bulk", json={"accountIds": account_ids})
        return read_list(data, None)[0]

    async def own_user(self) -> dict[str, Any]:
        return await self._call("GET", f"{_V1}/user/current")
