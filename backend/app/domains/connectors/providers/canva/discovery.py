"""What an administrator can choose: all projects, a top folder, or a folder by its link."""

from __future__ import annotations

from app.domains.connectors.providers.canva.client import (
    CanvaClient,
    CanvaForbiddenError,
    CanvaNotFoundError,
    CanvaRefusedError,
)
from app.domains.connectors.providers.canva.config import ROOT, folder_of_link
from app.domains.connectors.providers.canva.normalizer import clean_title
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    SourcePage,
)

ALL_PROJECTS = "All projects (every folder)"


def _source(folder_id: str, name: str) -> ExternalSource:
    return ExternalSource(
        provider_source_id=folder_id,
        name=name,
        source_type="folder",
        url=None if folder_id == ROOT else f"https://www.canva.com/folder/{folder_id}",
    )


async def _linked(client: CanvaClient, folder_id: str) -> SourcePage:
    try:
        data = await client.get(f"/v1/folders/{folder_id}")
    except (CanvaForbiddenError, CanvaNotFoundError, CanvaRefusedError) as exc:
        raise ConnectorPermissionError(
            "This Canva account cannot open that folder. Check the link."
        ) from exc
    folder = data.get("folder")
    name = folder.get("name") if isinstance(folder, dict) else None
    return SourcePage(sources=[_source(folder_id, clean_title(name, f"Folder {folder_id}"))])


async def find_sources(
    client: CanvaClient, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    text = (query or "").strip()
    if linked := folder_of_link(text):
        return await _linked(client, linked)
    params: dict[str, str | int] = {"item_types": "folder", "limit": min(max(page_size, 1), 100)}
    if cursor:
        params["continuation"] = cursor
    data = await client.get(f"/v1/folders/{ROOT}/items", params)
    rows = data.get("items")
    if not isinstance(rows, list):
        raise ConnectorProviderUnavailableError("The answer of Canva has no list of folders.")
    found = [] if cursor else [_source(ROOT, ALL_PROJECTS)]
    for row in rows:
        folder = row.get("folder") if isinstance(row, dict) else None
        if isinstance(folder, dict) and isinstance(folder.get("id"), str) and folder["id"]:
            found.append(
                _source(folder["id"], clean_title(folder.get("name"), f"Folder {folder['id']}"))
            )
    following = data.get("continuation")
    return SourcePage(
        sources=[source for source in found if text.casefold() in source.name.casefold()],
        next_cursor=following if isinstance(following, str) and following else None,
    )
