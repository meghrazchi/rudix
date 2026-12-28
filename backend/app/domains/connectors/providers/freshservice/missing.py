"""Articles that a walk did not list: read by id before they count as gone."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.freshservice.articles import is_published
from app.domains.connectors.providers.freshservice.client import (
    FreshserviceClient,
    FreshserviceFolderDeniedError,
    FreshserviceNotFoundError,
)
from app.domains.connectors.providers.freshservice.config import Settings
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# Missing articles that are read in one page of a delta.
CHECKS_PER_PAGE = 10


async def read_article(
    client: FreshserviceClient, settings: Settings, number: int
) -> dict[str, Any] | None:
    """The article if it is published in the workspace now."""
    article = await client.record(f"/api/v2/solutions/articles/{number}", "article")
    return article if is_published(article, settings.workspace) else None


async def is_there(
    client: FreshserviceClient, settings: Settings, number: int, folders: dict[int, bool]
) -> bool:
    """Whether an article that was not listed is published in a folder the key can still open.
    ``folders`` keeps the answers of this call."""
    article = await read_article(client, settings, number)
    if article is None:
        return False
    folder_id = article.get("folder_id")
    if type(folder_id) is not int:
        return False
    if folder_id not in folders:
        try:
            folder = await client.record(f"/api/v2/solutions/folders/{folder_id}", "folder")
            folders[folder_id] = folder.get("deleted") is not True
        except (FreshserviceNotFoundError, FreshserviceFolderDeniedError):
            folders[folder_id] = False
    return folders[folder_id]


async def missing_page(
    client: FreshserviceClient, settings: Settings, numbers: list[int]
) -> tuple[list[int], list[int], list[int]]:
    """The articles that are gone, those that are there, and those that were not read yet.

    Lists are paged by number, so an article slips past when another one is deleted or when it
    moves to a folder that was read before.
    """
    folders: dict[int, bool] = {}
    gone: list[int] = []
    kept: list[int] = []
    for number in numbers[:CHECKS_PER_PAGE]:
        try:
            there = await is_there(client, settings, number, folders)
        except (FreshserviceNotFoundError, FreshserviceFolderDeniedError):
            there = False
        except (ConnectorPermissionError, ConnectorContentError):
            there = True  # refused or too large to read, so not known to be gone
        (kept if there else gone).append(number)
    return gone, kept, numbers[CHECKS_PER_PAGE:]
