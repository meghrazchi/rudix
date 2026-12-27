"""The text of one card or the bytes of one file, with who may read the board at this moment."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.trello.client import TrelloClient
from app.domains.connectors.providers.trello.config import Settings, is_id
from app.domains.connectors.providers.trello.normalizer import (
    card_text,
    title_of,
    wanted_file,
)
from app.domains.connectors.providers.trello.reader import (
    CARD_PARAMS,
    Board,
    home_workspace,
    open_board,
    open_lists,
    read_board_row,
    read_comments,
)
from app.domains.connectors.services.provider_adapter import ConnectorContentError, Download


@dataclass(frozen=True)
class _Card:
    row: dict[str, Any]
    board: Board
    list_name: str


async def _live_card(client: TrelloClient, settings: Settings, card_id: str) -> _Card:
    """The card if it is still synced, else a refusal of this one item."""
    row = await client.one(f"/cards/{card_id}", **CARD_PARAMS)
    board_id = str(row.get("idBoard"))
    if row.get("closed") is True or (settings.board_ids and board_id not in settings.board_ids):
        raise ConnectorContentError("The Trello card is archived or on another board now.")
    if not is_id(board_id):
        raise ConnectorContentError("The Trello card names no board.")
    board_row = await read_board_row(client, board_id)
    home = await home_workspace(client, settings)
    board = await open_board(client, board_id, board_row, home)
    lists = await open_lists(client, board_id) if board else {}
    list_name = lists.get(str(row.get("idList")))
    if board is None or list_name is None:
        raise ConnectorContentError("The Trello card is archived now.")
    return _Card(row, board, list_name)


def _file_name(title: str) -> str:
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]


async def read_content(
    client: TrelloClient, settings: Settings, provider_item_id: str
) -> Download | None:
    kind, _, rest = provider_item_id.partition(":")
    ids = rest.split(":")
    if not all(is_id(value) for value in ids):
        return None
    if kind == "card" and len(ids) == 1:
        card = await _live_card(client, settings, ids[0])
        comments = await read_comments(client, settings, card.row)
        text = card_text(card.row, card.board.name, card.list_name, comments)
        name = f"{_file_name(title_of(card.row, 'Card'))}.txt"
        return Download(text.encode("utf-8"), name, "text/plain", card.board.access)
    if kind == "attachment" and len(ids) == 2 and settings.include_attachments:
        card_id, attachment_id = ids
        card = await _live_card(client, settings, card_id)
        path = f"/cards/{card_id}/attachments/{attachment_id}"
        attachment = await client.one(path)
        wanted = wanted_file(settings, attachment)
        if wanted is None:
            return None
        name, mime, _ = wanted
        content = await client.download(
            f"{path}/download/{quote(name, safe='')}", settings.max_bytes
        )
        return None if content is None else Download(content, name, mime, card.board.access)
    return None
