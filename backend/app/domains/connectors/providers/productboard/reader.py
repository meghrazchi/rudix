"""Reads of Productboard: field names, the path of an entity, and documents from rows."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.productboard.client import (
    ProductboardClient,
    ProductboardRefusedError,
    is_id,
    page_cursor,
)
from app.domains.connectors.providers.productboard.config import Settings
from app.domains.connectors.providers.productboard.normalizer import (
    Document,
    Scope,
    entity_document,
    fields_of,
    name_of,
    note_document,
    parent_in,
    relationships,
)
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

NOTHING_READABLE = "Productboard lets this sign-in read nothing. Check its role and scopes."
MAX_DEPTH = 8
_MAX_CONFIGURATION_PAGES = 10
_MAX_RELATIONSHIP_PAGES = 10

# Type -> custom field id -> name.
Schema = dict[str, dict[str, str]]


class Memory:
    def __init__(self) -> None:
        # Name and parent of an entity, for the path of those below it.
        self.nodes: ScopedMemory[tuple[str, str | None]] = ScopedMemory(max_entries=20_000)
        self.schema: ScopedMemory[Schema] = ScopedMemory(max_entries=100)
        # Keyed by item and hash of its text: an older text is never taken for a newer one.
        self.texts: ScopedMemory[str] = ScopedMemory(max_entries=400)


class Reader:
    def __init__(
        self,
        client: ProductboardClient,
        credential: Mapping[str, Any],
        settings: Settings,
        memory: Memory,
    ) -> None:
        self.client = client
        self.settings = settings
        self.memory = memory
        self._credential = dict(credential)

    async def schema(self, *, fresh: bool = False) -> Schema:
        """The entity types of this workspace with the names of their fields."""
        known = None if fresh else self.memory.schema.get(self._credential, "schema")
        if known is not None:
            return known
        schema: Schema = {}
        query: dict[str, str] = {}
        for _ in range(_MAX_CONFIGURATION_PAGES):
            try:
                answer = await self.client.get("entities/configurations", query)
            except ProductboardRefusedError as refused:
                raise ConnectorPermissionError(NOTHING_READABLE) from refused
            for entry in list_rows(answer):
                fields = entry.get("fields")
                schema[str(entry.get("type"))] = {
                    field_id: str(field.get("name") or field_id)
                    for field_id, field in (fields if isinstance(fields, dict) else {}).items()
                    if is_id(field_id) and isinstance(field, dict)
                }
            cursor = page_cursor(answer)
            if cursor is None:
                break
            query = {"pageCursor": cursor}
        if not schema:
            raise ConnectorProviderUnavailableError("Productboard named no item types.")
        self.memory.schema.put(self._credential, "schema", schema)
        return schema

    def remember(self, row: Mapping[str, Any]) -> None:
        entries, more = relationships(row)
        parent = parent_in(entries)
        if parent is not None or ("relationships" in row and not more):
            self.memory.nodes.put(self._credential, row["id"], (name_of(row), parent))

    async def _parent(self, row: Mapping[str, Any]) -> str | None:
        entries, more = relationships(row)
        parent = parent_in(entries)
        if parent is not None or ("relationships" in row and not more):
            return parent
        query = {"type": "parent"}
        for _ in range(_MAX_RELATIONSHIP_PAGES):
            try:
                answer = await self.client.get(f"entities/{row['id']}/relationships", query)
            except ProductboardRefusedError:
                return None
            parent = parent_in(list_rows(answer))
            cursor = page_cursor(answer)
            if parent is not None or cursor is None:
                break
            query = {"type": "parent", "pageCursor": cursor}
        return parent

    async def path(self, row: Mapping[str, Any]) -> list[str]:
        """Names of the items above this one, the highest first."""
        names: list[str] = []
        seen = {str(row["id"])}
        parent = await self._parent(row)
        while is_id(parent) and parent not in seen and len(seen) <= MAX_DEPTH:
            assert parent is not None
            seen.add(parent)
            node = self.memory.nodes.get(self._credential, parent)
            if node is None:
                try:
                    above = (await self.client.get(f"entities/{parent}")).get("data")
                except ProductboardRefusedError:
                    break
                if not isinstance(above, dict):
                    break
                node = (name_of(above), await self._parent({**above, "id": parent}))
                self.memory.nodes.put(self._credential, parent, node)
            if node[0]:
                names.insert(0, node[0])
            parent = node[1]
        return names

    def wanted(self, row: Mapping[str, Any]) -> bool:
        return is_id(row.get("id")) and (
            self.settings.include_archived or fields_of(row).get("archived") is not True
        )

    async def document(self, scope: Scope, kind: str, row: Mapping[str, Any]) -> Document:
        if kind == "note":
            return note_document(scope, row)
        custom = (await self.schema()).get(kind, {})
        return entity_document(scope, row, kind=kind, path=await self.path(row), custom=custom)

    def keep(self, document: Document) -> None:
        item = document.item
        key = (item.provider_item_id, item.content_hash)
        if len(document.text) <= 100_000:
            self.memory.texts.put(self._credential, key, document.text)

    def kept(self, item_id: str, digest: str) -> str | None:
        return self.memory.texts.pop(self._credential, (item_id, digest))


def list_rows(answer: Mapping[str, Any]) -> list[dict[str, Any]]:
    data = answer.get("data")
    if not isinstance(data, list):
        raise ConnectorProviderUnavailableError("Productboard sent a list without its items.")
    return [row for row in data if isinstance(row, dict)]
