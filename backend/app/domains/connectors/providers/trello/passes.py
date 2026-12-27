"""One page of a pass: the open cards of the chosen boards, board after board.

Trello has no list of changes that names every edit, so each run reads all cards; unchanged ones
cost nothing later because their hash stays. The cursor holds only ids:

- ``boards``: what is still to read, ``before``: the last card read of the first of them;
- ``home``: the Workspace this connection reads;
- ``opened``: whether any chosen board could be read so far.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.trello.client import (
    TrelloClient,
    TrelloNotFoundError,
)
from app.domains.connectors.providers.trello.config import Settings
from app.domains.connectors.providers.trello.normalizer import (
    Scope,
    attachment_records,
    card_record,
    card_text,
)
from app.domains.connectors.providers.trello.reader import (
    CARD_PARAMS,
    Board,
    card_ids,
    home_workspace,
    open_board,
    open_lists,
    read_board_row,
    read_comments,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

State = dict[str, Any]

# Every card with comments costs one call, and a page must end in time.
CARDS_PER_PAGE = 20
# Empty boards gone through in one page at most.
BOARDS_PER_PAGE = 3


@dataclass
class Page:
    items: list[NormalizedExternalItem]
    state: State | None


async def read_page(
    client: TrelloClient,
    settings: Settings,
    scope: Scope,
    state: State,
    mode: str,
    page_size: int,
) -> Page:
    """The next cards; a cursor of the other kind of run starts from the beginning."""
    if state.get("mode") != mode:
        state = {
            "mode": mode,
            "boards": list(settings.board_ids),
            "home": await home_workspace(client, settings),
            "opened": False,
        }
    else:
        state = dict(state)
    items: list[NormalizedExternalItem] = []
    looked = 0
    while state["boards"] and not items and looked < BOARDS_PER_PAGE:
        looked += 1
        items = await _cards(client, settings, scope, state, max(1, page_size))
    if state["boards"]:
        return Page(items, state)
    if not state["opened"]:
        # Going on would remove every card because of a lost membership.
        raise ConnectorPermissionError(
            "None of the chosen Trello boards can be opened. Check the account of the token "
            "or choose the boards again."
        )
    return Page(items, None)


async def _cards(
    client: TrelloClient, settings: Settings, scope: Scope, state: State, page_size: int
) -> list[NormalizedExternalItem]:
    """The next cards of the first board; moves ``state`` on."""
    board_id = state["boards"][0]
    before = state.get("before")
    row = await read_board_row(client, board_id)
    state["opened"] = state["opened"] or row is not None
    board = await open_board(client, board_id, row, state["home"])
    lists: dict[str, str] = {}
    waiting: list[str] = []
    if board is not None:
        try:
            lists = await open_lists(client, board_id)
            waiting = await card_ids(client, board_id, lists)
        except TrelloNotFoundError:
            # Deleted just now.
            waiting = []
    if before:
        waiting = [card_id for card_id in waiting if card_id < before]
    batch = waiting[: min(page_size, CARDS_PER_PAGE)]
    items: list[NormalizedExternalItem] = []
    for card_id in batch:
        assert board is not None
        items += await _card(client, settings, scope, board, lists, card_id)
    if len(waiting) > len(batch):
        state["before"] = batch[-1]
    else:
        state["boards"] = state["boards"][1:]
        state.pop("before", None)
    return items


async def _card(
    client: TrelloClient,
    settings: Settings,
    scope: Scope,
    board: Board,
    lists: dict[str, str],
    card_id: str,
) -> list[NormalizedExternalItem]:
    """A card and its files; nothing when it was removed since the listing."""
    try:
        card = await client.one(f"/cards/{card_id}", **CARD_PARAMS)
        list_name = lists.get(str(card.get("idList")))
        if list_name is None or card.get("closed") is True or card.get("idBoard") != board.id:
            return []
        comments = await read_comments(client, settings, card)
    except TrelloNotFoundError:
        return []
    text = card_text(card, board.name, list_name, comments)
    return [
        card_record(scope, card, board.id, text, board.access),
        *attachment_records(scope, settings, card, board.id, board.access),
    ]
