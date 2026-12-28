"""What an administrator can choose from: workspaces first, then single sheets."""

from __future__ import annotations

from app.domains.connectors.providers.smartsheet.client import (
    MAX_ITEMS,
    SmartsheetClient,
    entries,
)
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage

_SHEETS = "s:"


async def list_sources(
    client: SmartsheetClient, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """One provider page. Smartsheet cannot filter by name, so a page may hold fewer matches."""
    wanted = (query or "").strip().casefold()
    cursor = cursor or ""
    if cursor.startswith(_SHEETS):
        number = cursor.removeprefix(_SHEETS)
        page = int(number) if number.isdecimal() else 1
        size = max(1, min(page_size, 100))
        answer = await client.get("/sheets", {"page": page, "pageSize": size})
        kind, found = "sheet", entries(answer, "data")
        total = answer.get("totalPages")
        following = f"{_SHEETS}{page + 1}" if isinstance(total, int) and page < total else None
    else:
        params: dict[str, str | int] = {"maxItems": MAX_ITEMS}
        if cursor.startswith("w:"):
            params["lastKey"] = cursor[2:]
        answer = await client.get("/workspaces", params)
        kind, found = "workspace", entries(answer, "data")
        key = answer.get("lastKey")
        following = f"w:{key}" if key and f"w:{key}" != cursor else f"{_SHEETS}1"
    sources = []
    for entry in found:
        name = str(entry.get("name") or "")
        label = f"{name} (workspace)" if kind == "workspace" else name
        if not isinstance(entry.get("id"), int) or wanted not in label.casefold():
            continue
        sources.append(
            ExternalSource(
                provider_source_id=f"{kind}:{entry['id']}",
                name=label or f"{kind} {entry['id']}",
                source_type=kind,
                url=str(entry.get("permalink") or "") or None,
            )
        )
    return SourcePage(sources=sources, next_cursor=following)
