"""The walk through the knowledge base: categories, folders, subfolders, articles.

Freshdesk has no list of changed articles, so every run walks everything. What is still to do
is a queue in the cursor; each entry is ``[kind, id, open, page, visibility, previous ids]`` and
costs one request. ``open`` says that every level above is visible to all users.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.freshdesk.access import ALL_USERS, article_access
from app.domains.connectors.providers.freshdesk.client import (
    FreshdeskClient,
    FreshdeskNotFoundError,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

PUBLISHED = 2
MAX_FOLDERS = 5000
MAX_PAGES = 500
# Folders nest six levels deep; more is a loop.
MAX_DEPTH = 10
_PATHS = {
    "categories": "/api/v2/solutions/categories",
    "folders": "/api/v2/solutions/categories/{}/folders",
    "subfolders": "/api/v2/solutions/folders/{}/subfolders",
    "articles": "/api/v2/solutions/folders/{}/articles",
}

Entry = list[Any]
Found = list[tuple[dict[str, Any], ItemAccess]]


def start() -> list[Entry]:
    return [["categories", 0, True, 1, 0, None]]


def _in_portal(category: dict[str, Any]) -> bool:
    """A category in no portal is shown to agents only. One portal accounts omit the field."""
    return category.get("visible_in_portals") != []


async def step(
    client: FreshdeskClient, queue: list[Entry], folders: int, page_size: int
) -> tuple[Found, list[Entry], int]:
    """One request: the articles it showed, the queue after it, and the folders met so far."""
    (kind, number, is_open, page, visibility, previous), rest = queue[0], queue[1:]
    try:
        rows, more = await client.page(_PATHS[kind].format(number), page, page_size)
    except FreshdeskNotFoundError:
        if kind == "categories":
            raise
        return [], rest, folders  # deleted since its parent was listed
    if more and page >= MAX_PAGES:
        raise ConnectorProviderUnavailableError("A Freshdesk list has too many pages.")
    if more:
        ids = [row["id"] for row in rows]
        if ids == previous:
            raise ConnectorProviderUnavailableError("Freshdesk repeats a page of a list.")
        rest = [[kind, number, is_open, page + 1, visibility, ids], *rest]
    found: Found = []
    children: list[Entry] = []
    if kind == "articles":
        access = article_access(visibility, open_above=is_open)
        found = [(row, access) for row in rows if row.get("status") == PUBLISHED]
    elif kind == "categories":
        children = [["folders", row["id"], _in_portal(row), 1, 0, None] for row in rows]
    else:
        if kind == "folders":
            # A subfolder is reached through its parent, whose visibility limits it.
            rows = [row for row in rows if row.get("parent_folder_id") is None]
        folders += len(rows)
        if folders > MAX_FOLDERS:
            raise ConnectorProviderUnavailableError("Freshdesk has more folders than supported.")
        for row in rows:
            seen = row.get("visibility")
            children.append(["articles", row["id"], is_open, 1, seen, None])
            if row.get("sub_folders_count"):
                below = is_open and seen == ALL_USERS
                children.append(["subfolders", row["id"], below, 1, 0, None])
    return found, children + rest, folders


async def read_article(
    client: FreshdeskClient, number: int
) -> tuple[dict[str, Any], ItemAccess] | None:
    """A published article with who may read it now; None for a draft."""
    article = await client.record(f"/api/v2/solutions/articles/{number}")
    if article.get("status") != PUBLISHED:
        return None
    return article, await _access_now(client, article)


async def _access_now(client: FreshdeskClient, article: dict[str, Any]) -> ItemAccess:
    """The folder of the article and every level above it, read by id."""
    folder_id = article.get("folder_id")
    own: object = None
    is_open = True
    category_id: object = None
    for depth in range(MAX_DEPTH):
        if type(folder_id) is not int:
            return ItemAccess.unknown()
        try:
            folder = await client.record(f"/api/v2/solutions/folders/{folder_id}")
        except FreshdeskNotFoundError:
            return ItemAccess.unknown()
        if depth == 0:
            own = folder.get("visibility")
        else:
            is_open = is_open and folder.get("visibility") == ALL_USERS
        category_id = folder.get("category_id", article.get("category_id"))
        folder_id = folder.get("parent_folder_id")
        if folder_id is None:
            break
    else:
        return ItemAccess.unknown()
    if type(category_id) is not int:
        return ItemAccess.unknown()
    try:
        category = await client.record(f"/api/v2/solutions/categories/{category_id}")
    except FreshdeskNotFoundError:
        return ItemAccess.unknown()
    return article_access(own, open_above=is_open and _in_portal(category))
