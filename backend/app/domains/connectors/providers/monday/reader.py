"""Reads boards, items, and docs for one call of the sync engine."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.monday.access import board_access
from app.domains.connectors.providers.monday.client import MondayClient
from app.domains.connectors.providers.monday.config import Settings
from app.domains.connectors.providers.monday.normalizer import (
    Scope,
    doc_ids,
    doc_record,
    file_records,
    item_record,
    item_text,
    number,
    optional_rows,
    rows,
)
from app.domains.connectors.providers.monday.queries import (
    BOARD,
    BOARD_ITEMS,
    DOCS,
    ITEM_UPDATES,
    ITEMS,
    KINDS,
    MORE_ITEMS,
    UPDATES_PER_PAGE,
    UPDATES_WITH_ITEM,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# Of an item with more comments the newest ones are read.
MAX_UPDATE_PAGES = 20
_REMEMBERED_TEXT = 200_000
RETIRED = frozenset({"archived", "deleted"})


@dataclass(frozen=True)
class BoardInfo:
    active: bool
    access: ItemAccess
    # Changes when every item of the board has to be written again: other readers, or another
    # name of the board, a group, or a column.
    signature: str


@dataclass
class Found:
    """What a list of items brought."""

    records: list[NormalizedExternalItem] = field(default_factory=list)
    files: dict[str, list[str]] = field(default_factory=dict)
    docs: set[str] = field(default_factory=set)


@dataclass(frozen=True)
class Chosen:
    boards: list[str]
    docs: list[str]


class Memory:
    """What saves calls between two pages. It may be empty at any time."""

    def __init__(self) -> None:
        self.boards: ScopedMemory[BoardInfo] = ScopedMemory(max_entries=500, ttl_seconds=600)
        # Text of listed items for the download that follows, instead of one call per item.
        self.texts: ScopedMemory[tuple[str, str]] = ScopedMemory(max_entries=200)


def _parts(settings: Settings) -> dict[str, bool]:
    return {
        "updates": settings.include_updates,
        "docs": settings.include_docs,
        "files": settings.include_files,
    }


async def read_items(
    client: MondayClient, settings: Settings, ids: Sequence[str]
) -> dict[str, dict[str, Any]]:
    """Items by id; those that are gone, or not visible any more, are missing."""
    data = await client.ask(ITEMS, ids=list(ids), **_parts(settings))
    return {number(item.get("id")): item for item in rows(data, "items")}


async def complete(
    client: MondayClient, settings: Settings, item: dict[str, Any]
) -> dict[str, Any]:
    """The item with all its comments, not only those that came with it."""
    if len(optional_rows(item, "updates")) < UPDATES_WITH_ITEM:
        return item
    updates: list[dict[str, Any]] = []
    for page in range(1, MAX_UPDATE_PAGES + 1):
        data = await client.ask(
            ITEM_UPDATES, ids=[item["id"]], page=page, files=settings.include_files
        )
        more = [row for found in rows(data, "items") for row in optional_rows(found, "updates")]
        updates += more
        if len(more) < UPDATES_PER_PAGE:
            break
    return {**item, "updates": updates}


class Reader:
    def __init__(
        self,
        client: MondayClient,
        credential: dict[str, Any],
        settings: Settings,
        memory: Memory,
        scope: Scope,
    ) -> None:
        self.client = client
        self.settings = settings
        self.scope = scope
        self._credential = credential
        self._memory = memory
        self.parts = _parts(settings)

    # -- boards ----------------------------------------------------------------------

    async def chosen(self) -> Chosen:
        data = await self.client.ask(KINDS, ids=list(self.settings.board_ids))
        found = {number(board.get("id")): board for board in rows(data, "boards")}
        if set(self.settings.board_ids) - set(found):
            # Going on without it would remove everything that came from there.
            raise ConnectorPermissionError(
                "A chosen monday.com board is missing, or this account cannot open it any more."
            )
        result = Chosen([], [])
        for board_id in self.settings.board_ids:
            kind, state = found[board_id].get("type"), found[board_id].get("state")
            if state in RETIRED:
                continue  # what came from there has to go
            if kind == "document":
                result.docs.append(board_id)
            elif kind in ("board", None):
                result.boards.append(board_id)
            else:
                raise ConnectorPermissionError("A chosen entry of monday.com is no board or doc.")
        return result

    def learn(self, board: Mapping[str, Any], me: Any) -> BoardInfo:
        """Keep what an answer says about a board."""
        access = board_access(board, me, nothing_hidden=self.settings.nothing_hidden)
        layout = [
            sorted([str(entry.get("id")), str(entry.get("title"))] for entry in entries)
            for entries in (optional_rows(board, "groups"), optional_rows(board, "columns"))
        ]
        info = BoardInfo(
            active=board.get("state") not in RETIRED,
            access=access,
            signature=hash_dict([board.get("name"), layout, access.digest()])[:16],
        )
        self._memory.boards.put(self._credential, number(board.get("id")), info)
        return info

    def only_board(self, data: Mapping[str, Any]) -> dict[str, Any]:
        boards = rows(data, "boards")
        if len(boards) != 1:
            raise ConnectorPermissionError(
                "A chosen monday.com board is missing, or this account cannot open it any more."
            )
        return boards[0]

    async def board(self, board_id: str) -> BoardInfo:
        info = self._memory.boards.get(self._credential, board_id)
        if info is None:
            data = await self.client.ask(BOARD, ids=[board_id])
            info = self.learn(self.only_board(data), data.get("me"))
        return info

    # -- items -----------------------------------------------------------------------

    async def page(
        self, board_id: str, cursor: str | None, limit: int
    ) -> tuple[BoardInfo, list[dict[str, Any]], str | None]:
        """One page of the active items of a board and the cursor of the next one."""
        if cursor is None:
            data = await self.client.ask(BOARD_ITEMS, ids=[board_id], limit=limit, **self.parts)
            board = self.only_board(data)
            info, listing = self.learn(board, data.get("me")), board.get("items_page")
            if not info.active:
                return info, [], None
        else:
            info = await self.board(board_id)
            data = await self.client.ask(MORE_ITEMS, cursor=cursor, limit=limit, **self.parts)
            listing = data.get("next_items_page")
        raw = listing.get("items") if isinstance(listing, dict) else None
        if (
            not isinstance(listing, dict)
            or "cursor" not in listing
            or not isinstance(raw, list)
            or not all(isinstance(item, dict) for item in raw)
        ):
            # Taken for the end, the rest of the board would be removed.
            raise ConnectorProviderUnavailableError("monday.com sent an incomplete list of items.")
        following = listing["cursor"]
        if following is not None and (not isinstance(following, str) or following == cursor):
            raise ConnectorProviderUnavailableError("monday.com sent the same page again.")
        return info, raw, following or None

    async def records(self, items: Sequence[dict[str, Any]], access: ItemAccess) -> Found:
        found = Found()
        for raw in items:
            item_id = number(raw.get("id"))
            if raw.get("parent_item"):
                continue  # a subitem is part of the text of its item
            item = await complete(self.client, self.settings, {**raw, "id": item_id})
            text = item_text(item)
            record = item_record(self.scope, item, text, access)
            found.records.append(record)
            if len(text) <= _REMEMBERED_TEXT:
                self._memory.texts.put(self._credential, item_id, (record.title, text))
            else:  # an older text must not be taken for this one
                self._memory.texts.pop(self._credential, item_id)
            files = file_records(self.scope, self.settings, item, access)
            found.records += files
            if files:
                found.files[item_id] = [file.provider_item_id for file in files]
            found.docs |= doc_ids(item)
        return found

    # -- docs ------------------------------------------------------------------------

    async def docs(self, object_ids: Sequence[str]) -> dict[str, NormalizedExternalItem]:
        """The docs that still exist, by object id. Their readers are those of the board entry
        monday.com keeps for every doc; without that entry they are unknown."""
        data = await self.client.ask(DOCS, ids=list(object_ids))
        infos = {
            number(board.get("id")): self.learn(board, data.get("me"))
            for board in rows(data, "boards")
        }
        found = {}
        for doc in rows(data, "docs"):
            object_id = number(doc.get("object_id"))
            info = infos.get(object_id)
            if info is None or info.active:
                access = info.access if info else ItemAccess.unknown()
                found[object_id] = doc_record(self.scope, doc, access)
        return found


def doc_signature(record: NormalizedExternalItem) -> str:
    access = record.access or ItemAccess.unknown()
    return hash_dict([record.content_hash, access.digest()])[:16]
