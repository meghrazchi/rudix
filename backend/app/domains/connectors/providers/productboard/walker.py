"""The listing: one entity type after the other, then the notes.

The cursor names the type, the page of Productboard, and how far into that page the last call
got, so that one call never handles more items than the engine asks for.
"""

from __future__ import annotations

from typing import Any

from app.core.logging import get_logger
from app.domains.connectors.providers.productboard.client import (
    ProductboardRefusedError,
    page_cursor,
)
from app.domains.connectors.providers.productboard.config import NOTE
from app.domains.connectors.providers.productboard.normalizer import Document, Scope
from app.domains.connectors.providers.productboard.reader import (
    NOTHING_READABLE,
    Reader,
    list_rows,
)
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

# Listing calls of one adapter call that bring no item.
MAX_EMPTY_CALLS = 10
MAX_ITEMS = 100

State = dict[str, Any]
_logger = get_logger("connectors.productboard")


async def _start(reader: Reader) -> State:
    schema = await reader.schema(fresh=True)
    kinds = [kind for kind in reader.settings.entity_types if kind in schema]
    if reader.settings.include_notes:
        kinds.append(NOTE)
    return {
        "chosen": reader.settings.chosen(),
        "kinds": kinds,
        "at": 0,
        "page": None,
        "skip": 0,
        "read": False,
        # The page position of this type was refused once, and the type started again.
        "again": False,
    }


async def walk(
    reader: Reader, scope: Scope, cursor: State, page_size: int
) -> tuple[list[Document], State | None]:
    """The next documents and where to go on; None after the last ones."""
    same = cursor.get("chosen") == reader.settings.chosen()
    state = dict(cursor) if same else await _start(reader)
    size = max(1, min(page_size, MAX_ITEMS))
    for _ in range(MAX_EMPTY_CALLS):
        if state["at"] >= len(state["kinds"]):
            break
        kind = state["kinds"][state["at"]]
        documents = await _page(reader, scope, kind, state, size)
        if documents:
            return documents, state if state["at"] < len(state["kinds"]) else None
    return [], state if state["at"] < len(state["kinds"]) else None


async def _page(reader: Reader, scope: Scope, kind: str, state: State, size: int) -> list[Document]:
    """Up to ``size`` documents of the page ``state`` names; moves ``state`` on."""
    query = {} if kind == NOTE else {"type[]": kind}
    if state["page"]:
        query["pageCursor"] = state["page"]
    try:
        answer = await reader.client.get("notes" if kind == NOTE else "entities", query)
    except ProductboardRefusedError as refused:
        if state["page"] and not state["again"]:
            state.update(page=None, skip=0, again=True)
            return []
        # The others are read all the same. What is missed now is asked for by id later.
        _logger.warning("connector.productboard.list_refused", item_type=kind)
        state.update(at=state["at"] + 1, page=None, skip=0, again=False)
        if state["at"] >= len(state["kinds"]) and not state["read"]:
            raise ConnectorPermissionError(NOTHING_READABLE) from refused
        return []
    rows = list_rows(answer)
    following = page_cursor(answer)
    state["read"] = True
    if kind != NOTE:
        for row in rows:
            if reader.wanted(row):
                reader.remember(row)
    part = rows[state["skip"] : state["skip"] + size]
    documents = []
    for row in part:
        if reader.wanted(row):
            documents.append(await reader.document(scope, kind, row))
    if state["skip"] + size < len(rows):
        state["skip"] += size
    elif following:
        state.update(page=following, skip=0)
    else:
        state.update(at=state["at"] + 1, page=None, skip=0, again=False)
    for document in documents:
        reader.keep(document)
    return documents
