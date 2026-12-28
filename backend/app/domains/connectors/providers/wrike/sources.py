"""What an administrator can choose: the spaces, folders, and projects the sign-in shows."""

from __future__ import annotations

from typing import Any

import httpx

from app.domains.connectors.providers.wrike.client import WrikeClient
from app.domains.connectors.providers.wrike.config import is_id
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    SourcePage,
)

_ORDER = {"space": 0, "folder": 1, "project": 1}


def _kind(entry: dict[str, Any]) -> str:
    if entry.get("space") is True:
        return "space"
    return "project" if isinstance(entry.get("project"), dict) else "folder"


async def list_sources(
    client: WrikeClient, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """The folder tree comes in one answer; the cursor is the place in the sorted list."""
    offset = cursor or "0"
    if not offset.isdecimal() or len(offset) > 9:
        raise ConnectorContentError("The place in the list of Wrike locations is not valid")
    entries = [
        entry
        for entry in await client.entries("/folders")
        if entry.get("scope") == "WsFolder" and is_id(entry.get("id"))
    ]
    parents: dict[str, str] = {}
    for entry in entries:
        children = entry.get("childIds")
        for child in children if isinstance(children, list) else []:
            parents.setdefault(str(child), entry["id"])
    wanted = (query or "").strip().casefold()
    found = sorted(
        (e for e in entries if wanted in str(e.get("title") or "").casefold()),
        key=lambda e: (_ORDER[_kind(e)], str(e.get("title") or "").casefold(), e["id"]),
    )
    start = int(offset)
    end = start + max(1, min(page_size, 200))
    return SourcePage(
        sources=[
            ExternalSource(
                provider_source_id=entry["id"],
                name=str(entry.get("title") or "").strip() or "Untitled",
                source_type=_kind(entry),
                url=_address(client.host, entry["id"]),
                parent_provider_source_id=parents.get(entry["id"]),
            )
            for entry in found[start:end]
        ],
        next_cursor=str(end) if end < len(found) else None,
    )


def _address(host: str, folder_id: str) -> str:
    return str(httpx.URL(f"https://{host}/open.htm", params={"id": folder_id}))
