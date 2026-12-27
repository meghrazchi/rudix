"""The listing of the chosen docs and folders; the full pass and the changes are both one.

What the token may not read (403) is left out and the rest goes on, as long as something of the
same kind can be read; a lost permission ends the run instead. What Coda does not serve for another
reason is left out too, but then a full pass ends with an error, so that nothing is removed.

Coda has no list of changes, so every run lists everything: first the docs behind the chosen
folders, then per doc its pages, its tables, and their rows. What is gone only a full pass can
tell, so every other run asks for one next.

The cursor holds ids and Coda's page tokens. No names, no text, no people.
"""

from __future__ import annotations

import copy
from typing import Any

from app.domains.connectors.providers.coda.client import (
    CodaClient,
    CodaDeniedError,
    CodaMissingError,
    CodaRefusedError,
    CodaTooLargeError,
    workspace_of_key,
)
from app.domains.connectors.providers.coda.config import Settings
from app.domains.connectors.providers.coda.normalizer import (
    Doc,
    Scope,
    one_line,
    page_item,
    row_item,
    row_text,
)
from app.domains.connectors.providers.coda.reader import (
    checked_id,
    read_access,
    read_table_columns,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

State = dict[str, Any]
CURSOR_VERSION = 2
PER_CALL = 100
# Rows with a longer text are read again at the download instead of being remembered.
MAX_REMEMBERED_CHARS = 100_000
# Steps of one page while nothing to sync is found.
MAX_STEPS = 10
MAX_RESTARTS = 5
MAX_DOCS = 2000
MAX_FOLDERS = 500
ROW_TABLE_TYPES = ("table", "database")


class Memory:
    """What saves calls between steps; every entry can be read again."""

    def __init__(self) -> None:
        self.pace: ScopedMemory[float] = ScopedMemory()
        self.docs: ScopedMemory[Doc] = ScopedMemory()
        # Settings -> the chosen folders with all folders below them.
        self.folders: ScopedMemory[frozenset[str]] = ScopedMemory()
        # (item id, content hash) -> (title, text) of a listed row.
        self.rows: ScopedMemory[tuple[str, str]] = ScopedMemory()


class Walker:
    def __init__(
        self,
        client: CodaClient,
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
        """The next items and where to go on; None after the last doc."""
        # A cursor of the run before, or of other settings, starts at the beginning.
        mark = {"v": CURSOR_VERSION, "pass": kind, "settings": self._settings.fingerprint()}
        if all(cursor.get(name) == value for name, value in mark.items()):
            state = copy.deepcopy(cursor)
        else:
            state = {**mark, **await self._start()}
        items: list[NormalizedExternalItem] = []
        for _ in range(MAX_STEPS):
            if items or not (state["tasks"] or state["docs"]):
                break
            if state["tasks"]:
                await self._find_docs(state)
            else:
                items = await self._doc_step(state, max(1, min(PER_CALL, page_size)))
        if state["tasks"] or state["docs"]:
            return items, state
        error = _error_at_the_end(kind, state)
        if error is None:
            return items, None
        if items:
            return items, state  # these are stored first; the next page tells the error
        raise error

    async def _start(self) -> State:
        workspace = self._settings.workspace_id or await workspace_of_key(self._client)
        tasks, docs = [], []
        for source in self._settings.sources:
            kind, _, found = source.partition(":")
            if kind == "folder":
                tasks.append(["folder", found])
            else:
                docs.append(found)
        return {
            "ws": workspace,
            "tasks": tasks,
            "docs": docs,
            "found": False,
            "folders": [],
            # Kinds of lists that were read, and that the token may not read.
            "read": [],
            "denied": [],
            "unclear": False,
        }

    def _own_workspace(self, state: State, entry: dict[str, Any]) -> None:
        if workspace_id_of(entry) != state["ws"]:
            raise ConnectorPermissionError(
                "A chosen Coda doc or folder belongs to another workspace. "
                "Connect each workspace by itself."
            )

    async def _find_docs(self, state: State) -> None:
        """One call for one folder: itself, a page of its docs, or a page of its folders."""
        kind, folder = state["tasks"][0]
        token = state.get("token")
        try:
            if kind == "folder":
                self._own_workspace(state, await self._client.get(f"folders/{folder}"))
                state["found"] = True
                state["folders"].append(folder)
                following = None
                state["tasks"] += [["docs", folder], ["children", folder]]
            elif kind == "docs":
                await self._client.wait_for_list()
                query = {"folderId": folder, "limit": str(PER_CALL)}
                entries, following = await self._client.page("docs", query, token)
                for entry in entries:
                    doc_id = checked_id(entry.get("id"))
                    if doc_id not in state["docs"]:
                        state["docs"].append(doc_id)
            else:
                await self._client.wait_for_list()
                path = f"folders/{folder}/children"
                entries, following = await self._client.page(path, {}, token)
                for entry in entries:
                    child = checked_id(entry.get("id"))
                    if entry.get("visibility") == "visible" and child not in state["folders"]:
                        state["tasks"].append(["folder", child])
        except CodaMissingError:
            following = None  # the folder was deleted; its docs go with it
        except CodaDeniedError:
            _note(state["denied"], "docs")
            following = None
        except CodaRefusedError:
            if "token" in state:
                self._restart(state)
                return
            state["unclear"] = True
            following = None
        if len(state["docs"]) > MAX_DOCS or len(state["tasks"]) > MAX_FOLDERS:
            raise ConnectorPermissionError("The chosen Coda folders hold too many docs.")
        if following:
            state["token"] = following
        else:
            state.pop("token", None)
            state["tasks"] = state["tasks"][1:]
        if not state["tasks"] and not state["unclear"]:
            key = self._settings.fingerprint()
            self._memory.folders.put(self._credential, key, frozenset(state["folders"]))

    def _restart(self, state: State) -> None:
        """A page token that Coda no longer takes: the list starts again, a few times."""
        state["restarts"] = state.get("restarts", 0) + 1
        if state["restarts"] > MAX_RESTARTS:
            raise ConnectorProviderUnavailableError("Coda does not let Rudix read a list.")
        del state["token"]

    async def _doc_step(self, state: State, limit: int) -> list[NormalizedExternalItem]:
        doc_id = state["docs"][0]
        try:
            if "stage" not in state:
                await self._open(state, doc_id)
                return []
            doc = self._memory.docs.get(self._credential, doc_id)
            if doc is None:
                doc = await self._read_doc(state, doc_id)
            if doc is None:
                _next_doc(state)
                return []
            stage, items = state["stage"], []
            if stage == "pages":
                items = await self._pages(state, doc, min(limit, state.get("limit", limit)))
            elif stage == "tables":
                await self._tables(state, doc)
            else:
                items = await self._rows(state, doc, min(limit, state.get("limit", limit)))
            _note(state["read"], stage)
            return items
        except (CodaRefusedError, CodaDeniedError) as exc:
            await self._refused(state, doc_id, exc, limit)
            return []

    async def _refused(self, state: State, doc_id: str, error: Exception, limit: int) -> None:
        """Leave out what cannot be read: one table, or the rest of the doc."""
        stage = state.get("stage", "docs")
        if stage != "docs":
            try:
                await self._client.get(f"docs/{doc_id}")
            except CodaMissingError:
                _next_doc(state)
                return
            except (CodaRefusedError, CodaDeniedError) as exc:
                stage, error = "docs", exc
        leave_out = _next_table if stage == "rows" else _next_doc
        if isinstance(error, CodaDeniedError):
            _note(state["denied"], stage)
        elif isinstance(error, CodaTooLargeError) and stage in ("pages", "rows"):
            smaller = min(limit, state.get("limit", limit)) // 4
            if smaller:
                # A page token belongs to the size it was asked with, so the list starts again.
                state.pop("token", None)
                state["limit"] = smaller
                return
            state["unclear"] = True
        elif "token" in state and stage != "docs" and not isinstance(error, CodaMissingError):
            self._restart(state)
            if stage == "tables":
                state["tables"] = []
            return
        elif not (stage == "rows" and isinstance(error, CodaMissingError)):
            state["unclear"] = True
        leave_out(state)

    async def _read_doc(self, state: State, doc_id: str) -> Doc | None:
        """None when the doc is gone or larger than Coda's API serves."""
        try:
            entry = await self._client.get(f"docs/{doc_id}")
        except CodaMissingError:
            return None
        self._own_workspace(state, entry)
        state["found"] = True
        _note(state["read"], "docs")
        if is_over_the_size_limit(entry):
            return None
        doc = Doc(
            id=doc_id,
            name=one_line(entry.get("name")) or doc_id,
            updated_at=str(entry.get("updatedAt") or ""),
            access=await read_access(self._client, doc_id, entry),
        )
        self._memory.docs.put(self._credential, doc_id, doc)
        return doc

    async def _open(self, state: State, doc_id: str) -> None:
        # Read anew at the start of a doc, so that every run sees who can open it now.
        if await self._read_doc(state, doc_id) is None:
            _next_doc(state)
        else:
            state["stage"] = "pages"

    async def _pages(self, state: State, doc: Doc, limit: int) -> list[NormalizedExternalItem]:
        query = {"limit": str(limit)}
        pages, following = await self._client.page(
            f"docs/{doc.id}/pages", query, state.get("token")
        )
        items = []
        for page in pages:
            checked_id(page.get("id"))
            # A synced page shows another doc with other readers; an embed has no text.
            if page.get("contentType") == "canvas":
                items.append(page_item(self._scope, doc, page))
        if following:
            state["token"] = following
        else:
            state.pop("token", None)
            if self._settings.include_rows:
                state.update(stage="tables", tables=[])
            else:
                _next_doc(state)
        return items

    async def _tables(self, state: State, doc: Doc) -> None:
        path = f"docs/{doc.id}/tables"
        query = {"limit": str(PER_CALL)}
        tables, following = await self._client.page(path, query, state.get("token"))
        # Views show rows of a table again.
        state["tables"] += [
            checked_id(table.get("id"))
            for table in tables
            if table.get("tableType") in ROW_TABLE_TYPES
        ]
        if following:
            state["token"] = following
            return
        state.pop("token", None)
        state["stage"] = "rows"
        if not state["tables"]:
            _next_doc(state)

    async def _rows(self, state: State, doc: Doc, limit: int) -> list[NormalizedExternalItem]:
        table_id = state["tables"][0]
        table = await self._client.get(f"docs/{doc.id}/tables/{table_id}")
        columns = await read_table_columns(self._client, doc.id, table_id)
        query = {"limit": str(limit), "valueFormat": "simpleWithArrays"}
        path = f"docs/{doc.id}/tables/{table_id}/rows"
        rows, following = await self._client.page(path, query, state.get("token"))
        name = one_line(table.get("name"))
        items = []
        for row in rows:
            checked_id(row.get("id"))
            found = row_text(doc.name, name, columns, row)
            if found is None:
                continue
            item = row_item(self._scope, doc, table_id, row, *found)
            items.append(item)
            if len(found[1]) <= MAX_REMEMBERED_CHARS:
                key = (item.provider_item_id, item.content_hash)
                self._memory.rows.put(self._credential, key, found)
        if following:
            state["token"] = following
        else:
            _next_table(state)
        return items


def workspace_id_of(entry: dict[str, Any]) -> object:
    workspace = entry.get("workspaceId")
    if workspace is None and isinstance(entry.get("workspace"), dict):
        workspace = entry["workspace"].get("id")
    return workspace


def is_over_the_size_limit(entry: dict[str, Any]) -> bool:
    size = entry.get("docSize")
    return isinstance(size, dict) and size.get("overApiSizeLimit") is True


def _note(kinds: list[str], kind: str) -> None:
    if kind not in kinds:
        kinds.append(kind)


def _lost(state: State) -> set[str]:
    """What the token may read nowhere: a lost permission, and not one closed doc or table."""
    return set(state["denied"]) - set(state["read"])


def _error_at_the_end(kind: str, state: State) -> Exception | None:
    """Why the listing must not count as whole, although there is nothing left to read."""
    if not state["found"] or "docs" in _lost(state):
        return ConnectorPermissionError(
            "None of the chosen Coda docs and folders can be read. Choose them again."
        )
    if _lost(state):
        return ConnectorPermissionError(
            "Coda does not let this API token read the pages or tables of the chosen docs. "
            "Nothing was removed."
        )
    if state["unclear"] and kind == "full":
        return ConnectorContentError(
            "Coda did not serve a part of the chosen docs. The rest was synced and nothing "
            "was removed."
        )
    return None


def _next_table(state: State) -> None:
    state.pop("token", None)
    state.pop("limit", None)
    state["tables"] = state["tables"][1:]
    if not state["tables"]:
        _next_doc(state)


def _next_doc(state: State) -> None:
    for name in ("token", "limit", "stage", "tables", "restarts"):
        state.pop(name, None)
    state["docs"] = state["docs"][1:]
