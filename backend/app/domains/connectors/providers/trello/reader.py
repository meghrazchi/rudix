"""Reads boards and cards of Trello for one call."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, TypeGuard

from app.domains.connectors.providers.trello.access import board_access
from app.domains.connectors.providers.trello.client import (
    TrelloClient,
    TrelloClosedError,
    TrelloNotFoundError,
)
from app.domains.connectors.providers.trello.config import Settings, is_id
from app.domains.connectors.providers.trello.normalizer import parts, text_of, title_of
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

BOARD_FIELDS = "name,closed,idOrganization,prefs"
CARD_PARAMS: Mapping[str, str] = {
    "fields": "name,desc,closed,idBoard,idList,url,dateLastActivity,due,labels,badges",
    "checklists": "all",
    "attachments": "true",
    "attachment_fields": "name,fileName,bytes,isUpload,date,pos",
}
# Trello's largest answer; a board with more cards is read in several.
LIST_LIMIT = 1000
MAX_LIST_PAGES = 20
# Of a card with more comments the newest ones are read.
MAX_COMMENTS = 1000


@dataclass(frozen=True)
class Board:
    id: str
    name: str
    # Empty for a board outside of any Workspace.
    workspace: str
    access: ItemAccess


async def read_board_row(client: TrelloClient, board_id: str) -> dict[str, Any] | None:
    """The board, archived or not, or None when it is deleted or closed to the account."""
    try:
        return await client.one(f"/boards/{board_id}", fields=BOARD_FIELDS)
    except (TrelloNotFoundError, TrelloClosedError):
        return None


def _is_live(row: Mapping[str, Any] | None) -> TypeGuard[Mapping[str, Any]]:
    return row is not None and row.get("closed") is not True


def workspace_id(row: Mapping[str, Any]) -> str:
    value = row.get("idOrganization")
    return str(value) if is_id(value) else ""


async def home_workspace(client: TrelloClient, settings: Settings) -> str | None:
    """The Workspace of the first chosen board that is there; the connection reads that one."""
    for board_id in settings.board_ids:
        row = await read_board_row(client, board_id)
        if _is_live(row):
            return workspace_id(row)
    return None


async def open_board(
    client: TrelloClient, board_id: str, row: Mapping[str, Any] | None, home: str | None
) -> Board | None:
    """The board of ``row`` with its readers, or None when there is nothing to read in it."""
    if not _is_live(row):
        return None
    try:
        memberships = await client.rows(f"/boards/{board_id}/memberships", filter="all")
    except ConnectorPermissionError:
        memberships = None
    workspace = workspace_id(row)
    access = board_access(row, memberships)
    if home is not None and workspace != home:
        # One connection reads one Workspace: the boards of another one stay closed.
        access = ItemAccess.unknown()
    return Board(board_id, title_of(row, "Board"), workspace, access)


async def open_lists(client: TrelloClient, board_id: str) -> dict[str, str]:
    """The names of the lists that are not archived."""
    rows = await client.rows(f"/boards/{board_id}/lists", filter="open", fields="name,closed")
    return {
        str(row["id"]): title_of(row, "List")
        for row in rows
        if is_id(row.get("id")) and row.get("closed") is not True
    }


async def card_ids(client: TrelloClient, board_id: str, lists: Mapping[str, str]) -> list[str]:
    """Every open card of the open lists, newest first.

    Only ids, so that the order of Trello's answer does not decide which cards are read: the
    pages of a pass are cut from this list.
    """
    found: set[str] = set()
    before = ""
    for _ in range(MAX_LIST_PAGES):
        params: dict[str, str | int] = {
            "filter": "open",
            "fields": "idList",
            "limit": LIST_LIMIT,
            "sort": "-id",
        }
        if before:
            params["before"] = before
        rows = await client.rows(f"/boards/{board_id}/cards", **params)
        if not all(is_id(row.get("id")) for row in rows):
            raise ConnectorProviderUnavailableError("Trello sent a card without an id.")
        # A card of an archived list is archived too, though Trello does not mark it.
        found.update(row["id"] for row in rows if str(row.get("idList")) in lists)
        if len(rows) < LIST_LIMIT:
            return sorted(found, reverse=True)
        oldest = min(row["id"] for row in rows)
        if before and oldest >= before:
            raise ConnectorProviderUnavailableError("Trello sends the same cards again and again.")
        before = oldest
    raise ConnectorPermissionError("A chosen Trello board has too many cards to read.")


async def read_comments(
    client: TrelloClient, settings: Settings, card: Mapping[str, Any]
) -> list[dict[str, Any]]:
    badges = card.get("badges")
    count = badges.get("comments") if isinstance(badges, Mapping) else None
    if not settings.include_comments or count == 0:
        return []
    rows = await client.rows(
        f"/cards/{card['id']}/actions",
        filter="commentCard,copyCommentCard",
        limit=MAX_COMMENTS,
    )
    return [row for row in parts(rows) if text_of(row.get("type")).endswith("ommentCard")]
