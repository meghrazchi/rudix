"""The boards an administrator can choose from."""

from __future__ import annotations

from app.domains.connectors.providers.trello.client import TrelloClient
from app.domains.connectors.providers.trello.config import is_id
from app.domains.connectors.providers.trello.normalizer import title_of
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage


async def list_sources(
    client: TrelloClient, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """Trello lists the boards of an account at once; they are handed out in pages."""
    rows = await client.rows(
        "/members/me/boards",
        filter="open",
        fields="name,url,closed",
        organization="true",
        organization_fields="displayName",
    )
    wanted = (query or "").strip().casefold()
    sources = []
    for row in rows:
        if not is_id(row.get("id")) or row.get("closed") is True:
            continue
        workspace = row.get("organization")
        where = str(workspace.get("displayName") or "") if isinstance(workspace, dict) else ""
        name = title_of(row, "Board")
        label = f"{name} ({where})" if where else name
        if wanted in label.casefold():
            sources.append(
                ExternalSource(
                    provider_source_id=row["id"],
                    name=label,
                    source_type="board",
                    url=str(row.get("url") or "") or None,
                )
            )
    sources.sort(key=lambda source: (source.name.casefold(), source.provider_source_id))
    start = int(cursor) if cursor and cursor.isdecimal() else 0
    end = start + max(1, page_size)
    return SourcePage(sources[start:end], str(end) if end < len(sources) else None)
