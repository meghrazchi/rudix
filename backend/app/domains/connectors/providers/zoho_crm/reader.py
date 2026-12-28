"""Reads records and notes for one adapter call, with as few API credits as possible.

A list of 200 rows costs one credit, but the notes of one record cost one too. So a pass over
many records first reads, 200 at a time, which records have notes at all (``NoteIndex``), and
then asks only for those.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.zoho_crm.access import record_access
from app.domains.connectors.providers.zoho_crm.client import (
    ZohoClient,
    ZohoRequestError,
    ZohoTooLargeError,
)
from app.domains.connectors.providers.zoho_crm.config import ZohoConfig
from app.domains.connectors.providers.zoho_crm.facts import Facts, has_more, rows_of
from app.domains.connectors.providers.zoho_crm.normalizer import (
    EPOCH,
    STATUS,
    parse_time,
    record_id,
    record_item,
    record_text,
    stamp,
)
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

IDS_PER_CALL = 100
MAX_ROWS = 200
MAX_NOTE_PAGES = 5
INDEX_CALLS = 10
MAX_INDEX_CALLS = 500
# After this time a page ends early and the cursor goes on behind the last record.
PAGE_SECONDS = 90
_SECOND = timedelta(seconds=1)
_NOTE_FIELDS = "Note_Title,Note_Content,Created_Time,Created_By,Owner,Parent_Id"

Row = dict[str, Any]


@dataclass
class NoteIndex:
    """The records that have notes, read in portions."""

    ids: set[str] = field(default_factory=set)
    token: str | None = None
    calls: int = 0
    done: bool = False
    # False when the list could not be read to its end: a missing id then says nothing.
    complete: bool = False


def next_token(payload: Mapping[str, Any] | None, used: Any) -> str:
    """The token of the following page of an answer that has more."""
    token = ((payload or {}).get("info") or {}).get("next_page_token")
    if not isinstance(token, str) or not token or token == used:
        raise ConnectorProviderUnavailableError("Zoho CRM list does not move on")
    return token


class Reader:
    def __init__(
        self,
        client: ZohoClient,
        config: ZohoConfig,
        facts: Facts,
        *,
        organization_id: str = "",
        connection_id: str = "",
        external_source_id: str | None = None,
    ) -> None:
        self.client = client
        self.config = config
        self.facts = facts
        self._ids = (organization_id, connection_id, external_source_id)
        self._started = asyncio.get_running_loop().time()
        # Set for a pass over many records.
        self.index: NoteIndex | None = None
        # Item id and hash -> text, for the download that follows.
        self.texts: dict[tuple[str, str], str] = {}

    @property
    def out_of_time(self) -> bool:
        return asyncio.get_running_loop().time() - self._started > PAGE_SECONDS

    # -- lists ----------------------------------------------------------------------

    def _fields(self, module: str) -> str:
        names = {"Owner", "Modified_Time", *self.facts.columns[module]}
        if module in self.facts.with_status:
            names.add(STATUS)
        return ",".join(sorted(names))

    async def changed(
        self, module: str, at: Mapping[str, Any], limit: int, *, converted: bool = False
    ) -> tuple[list[Row], dict[str, Any] | None]:
        """Records from ``at["since"]`` on, oldest change first, and where to go on.

        Every page starts at the time the last one ended with, so records that change
        meanwhile cannot push others out of the list, and there is no end at the 100,000
        records Zoho gives per page token. A token is only needed when one second has more
        records than a page, or when Zoho does not apply the time (``plain``).
        """
        since, token = str(at["since"]), at.get("token")
        size = min(int(at.get("size") or limit), limit, MAX_ROWS)
        params: dict[str, str | int] = {
            "fields": "Modified_Time" if converted else self._fields(module),
            "sort_by": "Modified_Time",
            "sort_order": "asc",
            "per_page": size,
        }
        if converted:
            params["converted"] = "true"
        if token:
            params["page_token"] = str(token)
        try:
            answer = await self.client.get(f"/{module}", params, since=since)
        except ZohoTooLargeError:
            if size == 1:
                raise ConnectorProviderUnavailableError(
                    "A Zoho CRM record is larger than the limit"
                ) from None
            # Another page size needs a new list: from the same time on.
            return [], {"since": since, "size": max(1, size // 4)}
        except ZohoRequestError:
            if not token:
                raise
            # The token ended (24 hours) or does not fit any more.
            return [], {key: at[key] for key in ("since", "size") if key in at}
        rows = rows_of(answer, "data")
        start = parse_time(since)
        fresh = [row for row in rows if parse_time(row.get("Modified_Time")) >= start]
        plain = bool(at.get("plain")) or len(fresh) < len(rows)
        if not has_more(answer):
            return fresh, None
        following: dict[str, Any] = {"since": since}
        if "size" in at:
            following["size"] = size
        newest = max((parse_time(row.get("Modified_Time")) for row in fresh), default=EPOCH)
        if newest - _SECOND > start and not plain:
            return fresh, {**following, "since": stamp(newest - _SECOND)}
        following["token"] = next_token(answer, token)
        return fresh, {**following, "plain": True} if plain else following

    async def by_ids(
        self, module: str, keys: Iterable[str], *, only_ids: bool = False
    ) -> dict[str, Row]:
        """The records that exist, without converted leads."""
        wanted = sorted(set(keys))
        found: dict[str, Row] = {}
        fields = "Modified_Time" if only_ids else self._fields(module)
        if only_ids and module in self.facts.with_status:
            fields += f",{STATUS}"
        for start in range(0, len(wanted), IDS_PER_CALL):
            part = wanted[start : start + IDS_PER_CALL]
            answer = await self.client.get(f"/{module}", {"ids": ",".join(part), "fields": fields})
            for row in rows_of(answer, "data"):
                if (key := record_id(row.get("id"))) in part and key:
                    found[key] = row
        return found

    # -- notes ----------------------------------------------------------------------

    async def advance(self, index: NoteIndex) -> None:
        """Reads the next portion of the list of all notes."""
        for _ in range(INDEX_CALLS):
            if index.done or self.out_of_time:
                return
            params: dict[str, str | int] = {"fields": "Parent_Id", "per_page": MAX_ROWS}
            if index.token:
                params["page_token"] = index.token
            try:
                answer = await self.client.get("/Notes", params)
            except (ZohoRequestError, ConnectorPermissionError):
                index.done = True  # over 100,000 notes, or the token ended
                return
            index.calls += 1
            index.ids |= {key for row in rows_of(answer, "data") if (key := note_parent(row)[1])}
            if not has_more(answer):
                index.done = index.complete = True
            elif index.calls >= MAX_INDEX_CALLS:
                index.done = True
            else:
                index.token = next_token(answer, index.token)

    async def _notes(self, module: str, key: str) -> list[Mapping[str, Any]]:
        if module not in self.facts.noted:
            return []
        if self.index and self.index.complete and key not in self.index.ids:
            return []
        found: list[Mapping[str, Any]] = []
        for page in range(1, MAX_NOTE_PAGES + 1):
            try:
                answer = await self.client.get(
                    f"/{module}/{key}/Notes",
                    {"fields": _NOTE_FIELDS, "page": page, "per_page": MAX_ROWS},
                )
            except (ConnectorContentError, ConnectorPermissionError):
                # The record is reported all the same: its fields and its readers are known.
                break
            found += [
                note
                for note in rows_of(answer, "data")
                # A related list can also hold the notes of linked records, which can have
                # fewer readers.
                if note_parent(note)[1] == key
            ]
            if not has_more(answer):
                break
        return found

    # -- items ----------------------------------------------------------------------

    async def text(self, module: str, row: Mapping[str, Any]) -> str:
        return record_text(
            module,
            row,
            await self._notes(module, str(row["id"])),
            columns=self.facts.columns[module],
            currency=self.facts.currency,
        )

    def access(self, module: str, row: Mapping[str, Any]) -> ItemAccess:
        return record_access(module, row.get("Owner"), self.facts.people, self.facts.names(module))

    async def item(self, module: str, row: Mapping[str, Any]) -> NormalizedExternalItem | None:
        """None for a row without a usable id."""
        if record_id(row.get("id")) is None:
            return None
        text = await self.text(module, row)
        organization_id, connection_id, source = self._ids
        item = record_item(
            module,
            row,
            text,
            self.access(module, row),
            columns=self.facts.columns[module],
            web=f"{self.config.web}/crm/org{self.facts.org}",
            organization_id=UUID(organization_id),
            connection_id=UUID(connection_id),
            external_source_id=UUID(source) if source else None,
        )
        self.texts[(item.provider_item_id, item.content_hash)] = text
        return item


def note_parent(note: Mapping[str, Any]) -> tuple[str | None, str | None]:
    """(module, record id) a note is written on."""
    parent = note.get("Parent_Id")
    if not isinstance(parent, Mapping):
        return None, None
    module = parent.get("module")
    name = module.get("api_name") if isinstance(module, Mapping) else None
    return name if isinstance(name, str) else None, record_id(parent.get("id"))
