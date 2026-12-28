"""The boards of the signed-in team, for an administrator to choose from."""

from __future__ import annotations

from app.domains.connectors.providers.miro.client import MiroClient, rows
from app.domains.connectors.providers.miro.config import is_board_id
from app.domains.connectors.providers.miro.normalizer import board_name, board_url
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    SourcePage,
)


async def find_boards(
    client: MiroClient, team_id: str, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """Miro ignores its own search when a team is named, so names are filtered here."""
    if cursor and not (cursor.isascii() and cursor.isdigit()):
        raise ConnectorContentError("The list of Miro boards must be started again.")
    offset = int(cursor or 0)
    page = await client.get(
        "/v2/boards",
        {"team_id": team_id, "limit": min(max(page_size, 1), 50), "offset": offset},
    )
    boards = rows(page)
    wanted = (query or "").strip().casefold()
    found = [
        ExternalSource(
            provider_source_id=board["id"],
            name=board_name(board),
            source_type="board",
            url=board_url(board),
        )
        for board in boards
        if is_board_id(board.get("id")) and wanted in board_name(board).casefold()
    ]
    following = offset + len(boards)
    total = page.get("total")
    more = bool(boards) and isinstance(total, int) and following < total
    return SourcePage(sources=found, next_cursor=str(following) if more else None)
