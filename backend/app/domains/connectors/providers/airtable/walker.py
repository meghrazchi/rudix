"""The listing of the chosen bases, table by table; the full pass and the changes are both one.

Airtable has no list of changes that a read-only app can poll: webhooks need a scope that also
writes, and a filter by "last modified" shows neither deleted records nor changed comments,
lookups, and names of linked records. A listing costs one call per 100 records and shows all of
it. What is gone only a full pass can tell, so every other run asks for one next.

The cursor holds the ids of the bases and tables still to read and Airtable's position in the
first table. No names, no text, no people.
"""

from __future__ import annotations

import copy
from typing import Any

from app.domains.connectors.providers.airtable.access import base_access, can_read
from app.domains.connectors.providers.airtable.client import (
    AirtableClient,
    AirtableExpiredError,
    AirtableRefusedError,
    AirtableTooLargeError,
)
from app.domains.connectors.providers.airtable.config import Settings
from app.domains.connectors.providers.airtable.normalizer import (
    Content,
    Scope,
    comment_count,
    file_items,
    item_id_of,
    record_content,
    record_item,
)
from app.domains.connectors.providers.airtable.schema import (
    Base,
    Table,
    dicts,
    one_line,
    read_tables,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

State = dict[str, Any]
CURSOR_VERSION = 1
RECORDS_PER_CALL = 100
# Steps of one page while only empty rows or tables are found.
MAX_STEPS = 10
MAX_RESTARTS = 20
MAX_BASE_PAGES = 100
_REMEMBERED_CHARS = 200_000
# Values as people see them, with the names of linked records.
AS_TEXT = {"cellFormat": "string", "timeZone": "utc", "userLocale": "en-gb"}


class Memory:
    """What saves calls between a page and its downloads; every entry can be read again."""

    def __init__(self) -> None:
        self.pace: ScopedMemory[float] = ScopedMemory()
        self.bases: ScopedMemory[Base] = ScopedMemory(max_entries=200)
        # Only records without comments: those are read when the text is.
        self.contents: ScopedMemory[Content] = ScopedMemory()


async def load_base(
    client: AirtableClient,
    credential: dict[str, Any],
    memory: Memory,
    base_id: str,
    *,
    fresh: bool = False,
) -> Base:
    known = None if fresh else memory.bases.get(credential, base_id)
    if known is not None:
        return known
    about = await client.get(
        f"meta/bases/{base_id}", {"include[]": "collaborators"}, base_id=base_id
    )
    schema = await client.get(f"meta/bases/{base_id}/tables", base_id=base_id)
    base = Base(
        id=base_id,
        name=one_line(about.get("name")) or base_id,
        access=base_access({**about, "id": base_id}),
        tables=read_tables(schema),
    )
    memory.bases.put(credential, base_id, base)
    return base


async def readable_bases(client: AirtableClient) -> set[str]:
    """Ids of the bases the person shared with this connection and can read as a whole."""
    found: set[str] = set()
    offset = None
    for _ in range(MAX_BASE_PAGES):
        answer = await client.get("meta/bases", {"offset": offset} if offset else None)
        found |= {str(b.get("id")) for b in dicts(answer.get("bases"), "bases") if can_read(b)}
        offset = answer.get("offset")
        if not offset:
            return found
    raise ConnectorProviderUnavailableError("Airtable lists too many bases.")


class Walker:
    def __init__(
        self,
        client: AirtableClient,
        credential: dict[str, Any],
        settings: Settings,
        memory: Memory,
        scope: Scope,
    ) -> None:
        self._client = client
        self._credential = credential
        self._settings = settings
        self._memory = memory
        self._scope = scope

    async def page(
        self, kind: str, cursor: State, page_size: int
    ) -> tuple[list[NormalizedExternalItem], State | None]:
        """The next items and where to go on; None after the last table."""
        # A cursor of the run before, or of other settings, starts at the beginning.
        mark = {"v": CURSOR_VERSION, "pass": kind, "settings": self._settings.fingerprint()}
        if all(cursor.get(name) == value for name, value in mark.items()):
            state = copy.deepcopy(cursor)
        else:
            state = {**mark, "bases": await self._chosen(), "tables": None, "files": False}
        items: list[NormalizedExternalItem] = []
        for _ in range(MAX_STEPS):
            items = await self._step(state, min(RECORDS_PER_CALL, page_size))
            if items or not state["bases"]:
                break
        return items, state if state["bases"] else None

    async def _chosen(self) -> list[str]:
        """A chosen base that is deleted or no longer shared is left out, so its records go."""
        readable = await readable_bases(self._client)
        chosen = [base_id for base_id in self._settings.base_ids if base_id in readable]
        if not chosen:
            raise ConnectorPermissionError(
                "None of the chosen Airtable bases can be read. Connect again and add them."
            )
        return chosen

    async def _step(self, state: State, limit: int) -> list[NormalizedExternalItem]:
        """One listing call at most; moves ``state`` on."""
        base_id = state["bases"][0]
        if state["tables"] is None:
            base = await self._base(base_id, fresh=True)
            state["tables"] = [table.id for table in base.tables]
            if not state["tables"]:
                _next_base(state)
            return []
        base = await self._base(base_id)
        table = base.table(state["tables"][0])
        if table is None:
            _next_table(state)
            return []
        wanted = self._wanted(table, files=state["files"])
        has_files = self._wanted(table, files=True) is not None
        if wanted is None:
            _next_part(state, has_files)
            return []
        offset = state.get("offset")
        limit = min(limit, state.get("limit", limit))
        request = {**wanted, "pageSize": limit, **({"offset": offset} if offset else {})}
        try:
            answer = await self._client.list_records(base_id, table.id, request)
        except AirtableExpiredError:
            _start_again(state)
            return []
        except AirtableTooLargeError:
            if limit == 1:
                raise
            state["limit"] = limit // 2
            return []
        except (ConnectorPermissionError, AirtableRefusedError):
            # Somebody deleted the table or a field in the meantime, or the refusal is real.
            if (await self._base(base_id, fresh=True)).table(table.id) == table:
                raise
            return []
        records = dicts(answer.get("records"), "records")
        items = self._items(base, table, records, files=state["files"])
        following = answer.get("offset")
        if not following:
            _next_part(state, has_files)
        elif following == offset:
            raise ConnectorProviderUnavailableError("Airtable repeated a page.")
        else:
            state["offset"] = str(following)
        return items

    async def _base(self, base_id: str, *, fresh: bool = False) -> Base:
        return await load_base(self._client, self._credential, self._memory, base_id, fresh=fresh)

    def _wanted(self, table: Table, *, files: bool) -> dict[str, Any] | None:
        """What to ask for; None when the table has no such fields."""
        if files:
            if not table.file_fields or not self._settings.include_files:
                return None
            return {"fields": list(table.file_fields), "returnFieldsByFieldId": True}
        if not table.text_fields:
            return None
        return {
            **AS_TEXT,
            "fields": [field_id for field_id, _ in table.text_fields],
            "returnFieldsByFieldId": True,
            **({"recordMetadata": ["commentCount"]} if self._settings.include_comments else {}),
        }

    def _items(
        self, base: Base, table: Table, records: list[dict[str, Any]], *, files: bool
    ) -> list[NormalizedExternalItem]:
        items: list[NormalizedExternalItem] = []
        for record in records:
            if files:
                items += file_items(self._scope, self._settings, base, table, record)
                continue
            content = record_content(base, table, record)
            if content is None:
                continue
            items.append(record_item(self._scope, base, table, record, content))
            key = item_id_of(base, table, record)
            if not comment_count(record) and len(content.text()) <= _REMEMBERED_CHARS:
                self._memory.contents.put(self._credential, key, content)
            else:
                self._memory.contents.pop(self._credential, key)
        return items


def _next_base(state: State) -> None:
    state.update(bases=state["bases"][1:], tables=None)


def _forget_position(state: State) -> None:
    for name in ("offset", "restarts", "limit"):
        state.pop(name, None)


def _next_table(state: State) -> None:
    _forget_position(state)
    state.update(tables=state["tables"][1:], files=False)
    if not state["tables"]:
        _next_base(state)


def _next_part(state: State, has_files: bool) -> None:
    """The files of a table come after its records, in a listing of their own."""
    if state["files"] or not has_files:
        _next_table(state)
        return
    _forget_position(state)
    state["files"] = True


def _start_again(state: State) -> None:
    """Airtable forgets a position after a break. Records that did not change cost nothing."""
    state["restarts"] = state.get("restarts", 0) + 1
    if "offset" not in state or state["restarts"] > MAX_RESTARTS:
        raise ConnectorProviderUnavailableError(
            "Airtable does not let Rudix read a table to its end."
        )
    del state["offset"]
