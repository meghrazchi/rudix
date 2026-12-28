"""Content search of Confluence Cloud: queries, pages, and the positions kept in a cursor.

``/content/search`` pages with the ``cursor`` of its ``next`` link; the former ``start``
parameter is ignored by the service. CQL dates have minutes and no time zone (the one of the
signed-in account counts), so a delta looks back one more day.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from typing import Any, NamedTuple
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

PAGE_EXPAND = "body.storage,version,space,ancestors,metadata.labels,history"
COMMENT_EXPAND = "body.storage,version,container"
_LOOK_BACK = timedelta(days=1)

# (cql, expand, cursor of the page, limit) -> (entries, cursor of the next page)
Search = Callable[[str, str, str | None, int], Awaitable[tuple[list[dict[str, Any]], str | None]]]


class Found(NamedTuple):
    pages: list[dict[str, Any]]
    comments: list[dict[str, Any]]
    # Where the same pass goes on, or None at its end.
    following: dict[str, Any] | None
    # What the next delta starts from.
    position: dict[str, Any]


def _quoted(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def build_cql(
    space_keys: list[str] | None,
    cql_filter: str | None,
    *,
    since: str | None = None,
    kind: str = "page",
) -> str:
    parts = [f'type = "{kind}"']
    if space_keys:
        parts.append(f"space.key in ({', '.join(_quoted(key) for key in space_keys)})")
    if since:
        moment = datetime.fromisoformat(since).astimezone(UTC) - _LOOK_BACK
        parts.append(f'lastModified >= "{moment:%Y-%m-%d %H:%M}"')
    if cql_filter:
        parts.append(f"({cql_filter})")
    return " AND ".join(parts) + " ORDER BY lastModified ASC"


def raise_for_status(response: httpx.Response) -> None:
    """Map Confluence HTTP errors to connector error types."""
    status = response.status_code
    if status == 200:
        return
    raise_for_rate_limit(status, dict(response.headers))
    if status == 401:
        raise ConnectorAuthError(
            "Confluence returned 401: credential is invalid or has insufficient scope."
        )
    if status == 403:
        raise ConnectorPermissionError("Confluence returned 403: no access to this content.")
    if status >= 500:
        raise ConnectorProviderUnavailableError(
            f"Confluence returned {status}: provider unavailable."
        )
    raise ConnectorContentError(f"Confluence did not accept the request (HTTP {status}).")


def read_page(response: httpx.Response, asked: str | None) -> tuple[list[dict[str, Any]], Any]:
    """The entries of a search answer and the cursor of the next page."""
    try:
        data = whole_characters(response.json())
    except ValueError:
        data = None
    results = data.get("results") if isinstance(data, dict) else None
    if not isinstance(data, dict) or not isinstance(results, list):
        raise ConnectorProviderUnavailableError("Confluence sent an unreadable answer.")
    link = (data.get("_links") or {}).get("next")
    if not link:
        following = None
    else:
        following = next(iter(parse_qs(urlsplit(str(link)).query).get("cursor", [])), None)
        if following is None or following == asked:
            raise ConnectorProviderUnavailableError("Confluence sent an unusable next page.")
    return [entry for entry in results if isinstance(entry, dict) and entry.get("id")], following


async def walk(
    search: Search,
    *,
    cursor: dict[str, Any],
    space_keys: list[str] | None,
    cql_filter: str | None,
    include_comments: bool,
    size: int,
    since: str | None = None,
) -> Found:
    """One page of a pass: all pages first, then all comments."""
    scope = scope_of(space_keys, cql_filter, include_comments)
    began = cursor.get("began") or datetime.now(UTC).isoformat()
    comments_turn = cursor.get("list") == "comments"
    token = cursor.get("cursor")
    pages: list[dict[str, Any]] = []
    comments: list[dict[str, Any]] = []
    if comments_turn:
        cql = build_cql(space_keys, None, since=since, kind="comment")
        found, token = await search(cql, COMMENT_EXPAND, token, size)
        comments = await _on_synced_pages(search, found, cql_filter)
    else:
        cql = build_cql(space_keys, cql_filter, since=since)
        pages, token = await search(cql, PAGE_EXPAND, token, size)
        comments_turn = token is None and include_comments
    following = None
    if token or (comments_turn and not cursor.get("list")):
        following = {"began": began, "scope": scope}
        following |= {"cursor": token} if token else {}
        following |= {"list": "comments"} if comments_turn else {}
    return Found(pages, comments, following, {"since": began, "scope": scope})


def scope_of(space_keys: list[str] | None, cql_filter: str | None, comments: bool) -> str:
    """What was chosen; a delta after another choice would miss the content of new spaces."""
    return build_cql(space_keys, cql_filter) + (" + comments" if comments else "")


async def _on_synced_pages(
    search: Search, comments: list[dict[str, Any]], cql_filter: str | None
) -> list[dict[str, Any]]:
    """Comments on pages only, and with a filter only on pages that match it."""
    on_pages = [entry for entry in comments if (entry.get("container") or {}).get("type") == "page"]
    ids = sorted({str(entry["container"]["id"]) for entry in on_pages if entry["container"]["id"]})
    if cql_filter and ids:
        cql = f'type = "page" AND id in ({", ".join(ids)}) AND ({cql_filter})'
        matching, _ = await search(cql, "version", None, len(ids))
        ids = [str(entry["id"]) for entry in matching]
    return [entry for entry in on_pages if str(entry["container"]["id"]) in ids]
