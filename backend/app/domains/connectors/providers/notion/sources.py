"""What an admin can choose from: pages and databases of the workspace, by name."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.notion.http import (
    MAX_PAGE_SIZE,
    NotionHttp,
    NotionNotFoundError,
    following_of,
    results_of,
)
from app.domains.connectors.providers.notion.normalizer import (
    extract_database_title,
    extract_page_title,
)
from app.domains.connectors.providers.notion.presence import is_trashed
from app.domains.connectors.providers.notion.tree import (
    DATABASE,
    PAGE,
    UnclearParentError,
    parent_of,
)
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    SourcePage,
)

_MAX_SEARCHES = 5
_MAX_LOOKUPS = 10


async def source_page(
    http: NotionHttp,
    access_token: str,
    *,
    query: str | None,
    cursor: str | None,
    page_size: int,
) -> SourcePage:
    """Without a search text only what is at the top; a search finds an entry at any depth."""
    text = " ".join((query or "").split())
    top = _Top(http, access_token)
    found: list[ExternalSource] = []
    size = max(1, min(page_size, MAX_PAGE_SIZE))
    for _ in range(_MAX_SEARCHES):
        body: dict[str, Any] = {"page_size": size}
        if text:
            body["query"] = text
        if cursor:
            body["start_cursor"] = cursor
        data = await http._post_json(access_token=access_token, path="/search", body=body)
        for entry in results_of(data):
            if entry.get("object") not in (PAGE, DATABASE) or is_trashed(entry):
                continue
            if text or await top.has(entry):
                found.append(_source(entry))
        cursor = following_of(data, cursor)
        if found or cursor is None:
            break
    return SourcePage(found, cursor)


class _Top:
    """Is an entry at the top of what Rudix can see? A page can be shared without its parent."""

    def __init__(self, http: NotionHttp, access_token: str) -> None:
        self._http = http
        self._access_token = access_token
        self._visible: dict[tuple[str, str], bool] = {}

    async def has(self, entry: dict[str, Any]) -> bool:
        try:
            above = parent_of(entry)
        except UnclearParentError:
            return False
        if above is None:
            return True
        kind, parent_id = above
        if kind == "block_id":
            return False
        if above not in self._visible:
            if len(self._visible) >= _MAX_LOOKUPS:
                return False  # a search still finds it
            self._visible[above] = await self._is_visible(kind, parent_id)
        return not self._visible[above]

    async def _is_visible(self, kind: str, entry_id: str) -> bool:
        path = f"/pages/{entry_id}" if kind == "page_id" else f"/databases/{entry_id}"
        try:
            await self._http._get_json(access_token=self._access_token, path=path)
        except NotionNotFoundError:
            return False
        except (ConnectorContentError, ConnectorPermissionError):
            return True
        return True


def _source(entry: dict[str, Any]) -> ExternalSource:
    kind = str(entry["object"])
    title = extract_database_title(entry) if kind == DATABASE else extract_page_title(entry)
    name = title.strip()
    if name in ("", entry["id"]):  # the id stands in for a missing title
        name = "Untitled"
    return ExternalSource(f"{kind}:{entry['id']}", name, kind, url=entry.get("url") or None)
