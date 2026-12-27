"""What an administrator can choose: the folders of the workspace, then its docs."""

from __future__ import annotations

import re

from app.domains.connectors.providers.coda.client import CodaClient
from app.domains.connectors.providers.coda.config import DOC_PATTERN, FOLDER_PATTERN
from app.domains.connectors.providers.coda.normalizer import link, one_line
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage

PER_PAGE = 100
_KINDS = {"f": ("folder", "folders", FOLDER_PATTERN), "d": ("doc", "docs", DOC_PATTERN)}


async def list_sources(
    client: CodaClient, workspace_id: str, *, query: str | None, cursor: str | None
) -> SourcePage:
    prefix, _, token = (cursor or "f:").partition(":")
    prefix = prefix if prefix in _KINDS else "f"
    kind, path, pattern = _KINDS[prefix]
    await client.wait_for_list()
    entries, following = await client.page(
        path, {"workspaceId": workspace_id, "limit": str(PER_PAGE)}, token or None
    )
    wanted = (query or "").strip().casefold()
    sources = []
    for entry in entries:
        found = str(entry.get("id") or "")
        name = one_line(entry.get("name")) or found
        if re.fullmatch(pattern, found) and wanted in name.casefold():
            sources.append(
                ExternalSource(
                    provider_source_id=f"{kind}:{found}",
                    name=f"{name} ({kind})",
                    source_type=kind,
                    url=link(entry.get("browserLink"), found),
                )
            )
    # The docs come after the last page of folders.
    rest = "d:" if prefix == "f" else None
    next_cursor = f"{prefix}:{following}" if following else rest
    return SourcePage(sources=sources, next_cursor=next_cursor)
