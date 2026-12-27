"""Is an item that the search did not return still there?

Notion documents that its search is no complete list, so each missing item is read by id. A
missing capability (403) says nothing about one page: it is raised and nothing is removed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.domains.connectors.providers.notion.http import (
    MAX_PAGE_SIZE,
    NotionHttp,
    NotionNotFoundError,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    MissingItem,
)
from app.models.enums import ExternalItemType

COMMENT_PREFIX = "comment:"


def is_trashed(entry: dict[str, Any]) -> bool:
    return bool(entry.get("in_trash") or entry.get("archived"))


class NotionPresence:
    """The answers of one call; comments of a page are read once."""

    def __init__(self, http: NotionHttp, access_token: str, *, include_comments: bool) -> None:
        self._http = http
        self._access_token = access_token
        self._include_comments = include_comments
        self._comments: dict[str, set[str]] = {}

    async def gone(self, items: Sequence[MissingItem]) -> set[str]:
        return {item.provider_item_id for item in items if await self._is_gone(item)}

    async def _is_gone(self, item: MissingItem) -> bool:
        try:
            if item.item_type == ExternalItemType.comment.value:
                return await self._comment_is_gone(item)
            # The adapter stores a database as a folder.
            kind = "databases" if item.item_type == ExternalItemType.folder.value else "pages"
            entry = await self._http._get_json(
                access_token=self._access_token, path=f"/{kind}/{item.provider_item_id}"
            )
        except NotionNotFoundError:
            return True  # deleted for good, or not shared any more: Notion does not tell which
        except ConnectorContentError:
            return False  # an answer nobody can read is no proof
        return is_trashed(entry)

    async def _comment_is_gone(self, item: MissingItem) -> bool:
        page_id = item.provider_parent_id
        if not self._include_comments or not page_id:
            return True
        if page_id not in self._comments:
            page = await self._http._get_json(
                access_token=self._access_token, path=f"/pages/{page_id}"
            )
            self._comments[page_id] = (
                set() if is_trashed(page) else await self._comment_ids(page_id)
            )
        return item.provider_item_id not in self._comments[page_id]

    async def _comment_ids(self, page_id: str) -> set[str]:
        try:
            found = await self._http._all_results(
                access_token=self._access_token,
                path="/comments",
                params={"block_id": page_id, "page_size": MAX_PAGE_SIZE},
            )
        except ConnectorPermissionError:
            # Reading comments is a capability of its own that may be switched off.
            return set()
        return {f"{COMMENT_PREFIX}{comment['id']}" for comment in found}
