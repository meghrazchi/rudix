"""The boards and docs an administrator can choose from."""

from __future__ import annotations

from app.domains.connectors.providers.monday.client import MondayClient
from app.domains.connectors.providers.monday.normalizer import number, rows, title_of
from app.domains.connectors.providers.monday.queries import BOARDS_TO_CHOOSE, MAX_IDS
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import SourcePage


async def list_sources(
    client: MondayClient, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """One page. The API cannot search by name, so a page may hold fewer matches."""
    limit = max(1, min(page_size, MAX_IDS))
    page = int(cursor) if cursor and cursor.isdecimal() else 1
    data = await client.ask(BOARDS_TO_CHOOSE, limit=limit, page=page)
    boards = rows(data, "boards")
    wanted = (query or "").strip().casefold()
    sources = []
    for board in boards:
        kind = board.get("type")
        if kind not in ("board", "document"):
            continue
        board_id = number(board.get("id"))
        workspace = board.get("workspace")
        where = title_of(workspace, "") if isinstance(workspace, dict) else ""
        name = title_of(board, f"Board {board_id}")
        label = f"{name} ({where})" if where else name
        if wanted in label.casefold():
            sources.append(
                ExternalSource(
                    provider_source_id=board_id,
                    name=label,
                    source_type="doc" if kind == "document" else "board",
                    url=str(board.get("url") or "") or None,
                )
            )
    return SourcePage(
        sources=sources, next_cursor=str(page + 1) if len(data["boards"]) == limit else None
    )
