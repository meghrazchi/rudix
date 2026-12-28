"""What was chosen in Notion, and which entries are below it.

An entry from the list to choose from ("page:<id>", "database:<id>") means that entry with
everything below it. A plain id, as typed in by an admin earlier, means only that page, or that
database with the pages in it. Notion has no call for "everything below", so a search returns
all entries and each one is followed upwards until it reaches a chosen one.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.notion.http import NotionHttp, NotionNotFoundError
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

PAGE, DATABASE = "page", "database"
_PATHS = {"page_id": "pages", "database_id": "databases", "block_id": "blocks"}
_MAX_DEPTH = 100


def plain_id(value: object) -> str:
    """Notion accepts and returns ids with and without hyphens."""
    return str(value or "").replace("-", "").strip().lower()


def _texts(value: object) -> list[str]:
    values = value if isinstance(value, list) else []
    return [text for one in values if (text := str(one).strip())]


@dataclass(frozen=True)
class Choice:
    # Read one by one, with the pages directly in the databases.
    pages: tuple[str, ...] = ()
    databases: tuple[str, ...] = ()
    # Those of them that also mean everything below, without hyphens.
    roots: frozenset[str] = frozenset()

    @property
    def is_all(self) -> bool:
        return not self.pages and not self.databases

    def is_read_directly(self, entry: dict[str, Any]) -> bool:
        parent = entry.get("parent")
        table = parent.get("database_id") if isinstance(parent, dict) else None
        chosen = {plain_id(one) for one in (*self.pages, *self.databases)}
        return plain_id(entry["id"]) in chosen or (
            table is not None and plain_id(table) in {plain_id(one) for one in self.databases}
        )


def read_choice(credential: dict[str, Any], provider_source_id: str | None) -> Choice:
    pages: list[str] = []
    databases = _texts(credential.get("database_ids"))
    roots = set()
    listed = [provider_source_id] if provider_source_id else _texts(credential.get("page_ids"))
    for entry in listed:
        kind, _, entry_id = entry.partition(":")
        if entry_id and kind in (PAGE, DATABASE):
            (pages if kind == PAGE else databases).append(entry_id)
            roots.add(plain_id(entry_id))
        else:
            pages.append(entry)
    return Choice(tuple(pages), tuple(databases), frozenset(roots))


@dataclass
class Parents:
    """What one pass learned: entry to its parent as (kind, id); None: at the top, or not
    visible to Rudix."""

    known: dict[str, tuple[str, str] | None] = field(default_factory=dict)


class UnclearParentError(Exception):
    """Notion did not say what is above an entry."""


def parent_of(entry: dict[str, Any]) -> tuple[str, str] | None:
    parent = entry.get("parent")
    kind = parent.get("type") if isinstance(parent, dict) else None
    if kind == "workspace":
        return None
    parent_id = parent.get(kind) if isinstance(parent, dict) and kind in _PATHS else None
    if not isinstance(parent_id, str) or not plain_id(parent_id).isalnum():
        raise UnclearParentError
    return str(kind), parent_id


class Tree:
    def __init__(
        self, http: NotionHttp, access_token: str, roots: Iterable[str], parents: Parents
    ) -> None:
        self._http = http
        self._access_token = access_token
        self._roots = frozenset(roots)
        self._parents = parents.known

    async def holds(self, entry: dict[str, Any]) -> bool | None:
        """Whether the entry is a chosen one or below one; None when that is not clear."""
        entry_id = plain_id(entry["id"])
        try:
            above = self._parents[entry_id] = parent_of(entry)
            for _ in range(_MAX_DEPTH):
                if entry_id in self._roots:
                    return True
                if above is None:
                    return False
                entry_id = plain_id(above[1])
                above = await self._above(*above)
        except UnclearParentError:
            return True if entry_id in self._roots else None
        return None

    async def _above(self, kind: str, entry_id: str) -> tuple[str, str] | None:
        key = plain_id(entry_id)
        if key in self._roots:
            return None  # reached; what is above it does not matter
        if key not in self._parents:
            try:
                entry = await self._http._get_json(
                    access_token=self._access_token, path=f"/{_PATHS[kind]}/{entry_id}"
                )
            except NotionNotFoundError:
                self._parents[key] = None
            except (ConnectorContentError, ConnectorPermissionError) as exc:
                raise UnclearParentError from exc
            else:
                self._parents[key] = parent_of(entry)
        return self._parents[key]
