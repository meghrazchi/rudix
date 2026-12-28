"""Notion connector adapter.

Implements the ConnectorProviderAdapter contract using the Notion REST API v1.

Credential dict shape (OAuth2, stored in decrypted_credential):
    {
        "auth_type": "oauth2",
        "access_token": "<integration-token>",
        "workspace_id": "workspace-uuid",         # from OAuth callback; used as root_id
        "page_ids": ["page:<id>", "database:<id>"],  # chosen, with everything below them
                                                   # older ones without a prefix: only that page
        "database_ids": ["db-id"],                 # older ones: a database and its pages
        "include_comments": false,                 # optional, default False
        "include_attachments": false,              # optional, default False
        "max_page_depth": 5,                       # optional, default 5 (block traversal)
    }

Every pass ends with a position {"since": "ISO-8601", "scope"}: when it began.
Full-sync cursor:  {"start_cursor": str, "began": "ISO-8601"}
Scoped cursor:     {"page_index": int, "db_index": int, "db_cursor": str | null, "began"}
Search below:      {"searching": true, "start_cursor": str, "began"}, after the scoped lists
Delta-sync cursor: the same with "since"; "trash" marks the last list, of trashed pages
Notion does not tell who may open a page, so the access of every item is unknown (closed).
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any, ClassVar, NamedTuple
from uuid import UUID

from app.domains.connectors.providers.notion.content import NotionContent
from app.domains.connectors.providers.notion.http import (
    DEFAULT_RETRIES,
    DEFAULT_TIMEOUT,
    MAX_PAGE_SIZE,
    following_of,
    results_of,
)
from app.domains.connectors.providers.notion.normalizer import (
    NOTION_FILE_BLOCK_TYPES,
    normalize_comment,
    normalize_database,
    normalize_file_block,
    normalize_page,
)
from app.domains.connectors.providers.notion.presence import NotionPresence, is_trashed
from app.domains.connectors.providers.notion.sources import source_page
from app.domains.connectors.providers.notion.tree import (
    DATABASE,
    PAGE,
    Choice,
    Parents,
    Tree,
    plain_id,
    read_choice,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    MissingItem,
    SourcePage,
)

_DEFAULT_MAX_DEPTH = 5
_MAX_BLOCK_FETCH_DEPTH = 10
# With chosen entries each result may need reads of what is above it, and most may lie elsewhere.
_MAX_BELOW = 50
_MAX_SEARCHES = 3
# The first call of a pass has a cursor with nothing else.
_STARTS_WITH = {"began", "since", "scope"}


def _require_access_token(credential: dict[str, Any]) -> str:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Notion credential is missing an access_token.")
    return token


def _workspace_id(credential: dict[str, Any]) -> str | None:
    return str(credential.get("workspace_id") or "").strip() or None


def _scope_of(credential: dict[str, Any], provider_source_id: str | None) -> str:
    """What was chosen; a delta after another choice would keep what is not chosen any more."""
    choice = read_choice(credential, provider_source_id)

    def names(kind: str, ids: tuple[str, ...]) -> str:
        """An entry with everything below it is another choice than the entry alone."""
        marked = (f"{kind}:{one}" if plain_id(one) in choice.roots else one for one in ids)
        return ",".join(sorted(marked))

    return f"pages {names(PAGE, choice.pages)} databases {names(DATABASE, choice.databases)}"


def _shared(
    organization_id: str, connection_id: str, external_source_id: str | None
) -> dict[str, Any]:
    return {
        "organization_id": UUID(organization_id),
        "connection_id": UUID(connection_id),
        "external_source_id": UUID(external_source_id) if external_source_id else None,
    }


class _Reader(NamedTuple):
    access_token: str
    workspace_id: str | None
    include_comments: bool
    # Ids every item gets.
    shared: dict[str, Any]
    choice: Choice
    tree: Tree


class NotionConnectorAdapter(NotionContent, ConnectorProviderAdapter):
    """Notion adapter: full sync + delta sync via search API.

    Pages (including database items) are returned as cloud_file/text/plain items
    so the sync engine fetches their block content and routes it through the
    document ingestion pipeline.  Databases are returned as folder items.
    """

    listing_may_omit: ClassVar[bool] = True

    def __init__(
        self, *, timeout: float = DEFAULT_TIMEOUT, max_retries: int = DEFAULT_RETRIES
    ) -> None:
        super().__init__(timeout=timeout, max_retries=max_retries)
        self._parents: ScopedMemory[Parents] = ScopedMemory()

    def _tree(self, credential: dict[str, Any], choice: Choice, *, starts: bool = False) -> Tree:
        """Parents are remembered for one pass; the next one sees what was moved."""
        parents = Parents()
        if choice.roots:
            known = None if starts else self._parents.get(credential, "run")
            parents = known or parents
            self._parents.put(credential, "run", parents)
        return Tree(self, _require_access_token(credential), choice.roots, parents)

    # ------------------------------------------------------------------
    # ConnectorProviderAdapter contract
    # ------------------------------------------------------------------

    async def list_items(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> ItemPage:
        if cursor.get("since"):
            # The empty last page: this cursor is where the next delta starts.
            return ItemPage(items=[], next_cursor=None, has_more=False)
        state = {"began": datetime.now(UTC).isoformat(), **cursor}
        items, _, following = await self._next_page(
            state,
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            page_size=page_size,
            shared=_shared(organization_id, connection_id, external_source_id),
        )
        scope = _scope_of(decrypted_credential, provider_source_id)
        position = {"since": state["began"], "scope": scope}
        return ItemPage(items=items, next_cursor=following or position, has_more=True)

    async def delta_sync(
        self,
        *,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        provider_source_id: str | None,
        decrypted_credential: dict,
        cursor: dict,
        page_size: int,
    ) -> DeltaPage:
        """The same lists as a full pass, and the trash; the engine skips what is unchanged.

        Notion has no change log, and a page that was shared later keeps its old time of change,
        so a list cannot stop at the time of the last pass.
        """
        scope = _scope_of(decrypted_credential, provider_source_id)
        if not cursor.get("since") or cursor.get("scope") != scope:
            return DeltaPage(full_pass_needed=True)
        state = {"began": datetime.now(UTC).isoformat(), **cursor}
        items, gone, following = await self._next_page(
            state,
            provider_source_id=provider_source_id,
            credential=decrypted_credential,
            page_size=page_size,
            shared=_shared(organization_id, connection_id, external_source_id),
        )
        if following is None and not state.get("trash") and not self._is_scoped(state):
            following = {"trash": True, "began": state["began"]}
        return DeltaPage(
            items=[
                *(DeltaItem(provider_item_id=item_id, is_deleted=True) for item_id in gone),
                *(
                    DeltaItem(provider_item_id=item.provider_item_id, is_deleted=False, item=item)
                    for item in items
                ),
            ],
            next_cursor={
                **(following or {}),
                "since": state["since"] if following else state["began"],
                "scope": scope,
            },
            has_more=following is not None,
        )

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        choice = read_choice(decrypted_credential, provider_source_id)
        if not choice.is_all and not choice.roots:
            # Chosen pages and databases are read one by one: the list is complete, and what is
            # not on it is gone or was taken out of the choice.
            return {item.provider_item_id for item in items}
        presence = NotionPresence(
            self,
            _require_access_token(decrypted_credential),
            include_comments=bool(decrypted_credential.get("include_comments", False)),
            tree=self._tree(decrypted_credential, choice) if choice.roots else None,
        )
        return await presence.gone(items)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Pages and databases, each standing for itself and everything below it."""
        return await source_page(
            self,
            _require_access_token(decrypted_credential),
            query=query,
            cursor=cursor,
            page_size=page_size,
        )

    async def fetch_attachments(
        self,
        *,
        provider_item_id: str,
        decrypted_credential: dict,
    ) -> list[NormalizedExternalItem]:
        if not bool(decrypted_credential.get("include_attachments", False)):
            return []

        access_token = _require_access_token(decrypted_credential)
        org_id = decrypted_credential.get("_organization_id")
        conn_id = decrypted_credential.get("_connection_id")
        if not org_id or not conn_id:
            return []

        try:
            org_uuid = UUID(org_id)
            conn_uuid = UUID(conn_id)
        except ValueError:
            return []

        try:
            blocks = await self._get_block_children(
                access_token=access_token,
                block_id=provider_item_id,
                max_results=50,
            )
        except (ConnectorContentError, ConnectorProviderUnavailableError):
            return []

        page_url = f"https://www.notion.so/{provider_item_id.replace('-', '')}"
        return [
            normalize_file_block(
                block,
                page_id=provider_item_id,
                page_url=page_url,
                organization_id=org_uuid,
                connection_id=conn_uuid,
                external_source_id=None,
                sync_version=1,
            )
            for block in blocks
            if block.get("type") in NOTION_FILE_BLOCK_TYPES
        ]

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        access_token = _require_access_token(decrypted_credential)

        # Attachment block download: provider_item_id = "block:<block_id>"
        if provider_item_id.startswith("block:"):
            block_id = provider_item_id[len("block:") :]
            return await self._download_block_file(
                access_token=access_token,
                block_id=block_id,
            )

        # Page content: render block tree to plain text
        max_depth = min(
            int(decrypted_credential.get("max_page_depth") or _DEFAULT_MAX_DEPTH),
            _MAX_BLOCK_FETCH_DEPTH,
        )
        return await self._render_page_to_text(
            access_token=access_token,
            page_id=provider_item_id,
            max_depth=max_depth,
        )

    # ------------------------------------------------------------------
    # Sync helpers
    # ------------------------------------------------------------------

    async def _next_page(
        self,
        state: dict[str, Any],
        *,
        provider_source_id: str | None,
        credential: dict[str, Any],
        page_size: int,
        shared: dict[str, Any],
    ) -> tuple[list[NormalizedExternalItem], list[str], dict[str, Any] | None]:
        """Items, ids of trashed or lost pages, and the cursor of the next page of this pass."""
        choice = read_choice(credential, provider_source_id)
        reader = _Reader(
            access_token=_require_access_token(credential),
            workspace_id=_workspace_id(credential),
            include_comments=bool(credential.get("include_comments", False)),
            shared=shared,
            choice=choice,
            tree=self._tree(credential, choice, starts=state.keys() <= _STARTS_WITH),
        )
        size = max(1, min(page_size, MAX_PAGE_SIZE))
        if choice.is_all:
            return await self._search_items(reader, state, size)
        if choice.roots and (state.get("searching") or state.get("trash")):
            return await self._search_below(reader, state, min(size, _MAX_BELOW))
        state["page_index"] = int(state.get("page_index", 0))
        items, gone, following = await self._list_scoped_items(
            reader, state, list(choice.pages), list(choice.databases), size
        )
        if following is None and choice.roots:
            del state["page_index"]
            following = {"searching": True, "began": state["began"]}
        return items, gone, following

    @staticmethod
    def _is_scoped(state: dict[str, Any]) -> bool:
        return "page_index" in state

    async def _search(
        self, reader: _Reader, state: dict[str, Any], page_size: int
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """One page of the search, and the cursor of the next one."""
        body: dict[str, Any] = {
            "page_size": page_size,
            "sort": {"direction": "descending", "timestamp": "last_edited_time"},
        }
        if state.get("trash"):
            # Left out of a search unless it is asked for.
            body["filter"] = {"in_trash": True}
        asked = state.get("start_cursor")
        if asked:
            body["start_cursor"] = asked
        data = await self._post_json(access_token=reader.access_token, path="/search", body=body)
        following = following_of(data, asked)
        if following is None:
            return results_of(data), None
        phase = {name: True for name in ("trash", "searching") if state.get(name)}
        return results_of(data), {"start_cursor": following, "began": state["began"], **phase}

    async def _search_items(
        self, reader: _Reader, state: dict[str, Any], page_size: int
    ) -> tuple[list[NormalizedExternalItem], list[str], dict[str, Any] | None]:
        results, following = await self._search(reader, state, page_size)
        return *await self._read(reader, results), following

    async def _search_below(
        self, reader: _Reader, state: dict[str, Any], page_size: int
    ) -> tuple[list[NormalizedExternalItem], list[str], dict[str, Any] | None]:
        """What the search finds below the chosen entries. An entry that is known to be somewhere
        else is reported as gone: it may have been moved away."""
        items: list[NormalizedExternalItem] = []
        gone: list[str] = []
        following: dict[str, Any] | None = state
        for _ in range(_MAX_SEARCHES):
            results, following = await self._search(reader, following or state, page_size)
            below = []
            for entry in results:
                if is_trashed(entry):
                    gone.append(entry["id"])
                    continue
                if entry.get("object") not in (PAGE, DATABASE) or (
                    reader.choice.is_read_directly(entry)
                ):
                    continue
                held = await reader.tree.holds(entry)
                if held:
                    below.append(entry)
                elif held is False:
                    gone.append(entry["id"])
            items, _ = await self._read(reader, below)
            if items or following is None:
                break
        return items, gone, following

    async def _read(
        self, reader: _Reader, results: list[dict[str, Any]]
    ) -> tuple[list[NormalizedExternalItem], list[str]]:
        items: list[NormalizedExternalItem] = []
        gone: list[str] = []
        for result in results:
            if result.get("object") not in ("page", "database"):
                continue
            if is_trashed(result):
                gone.append(result["id"])
                continue
            if result["object"] == "database":
                items.append(
                    normalize_database(
                        result, workspace_id=reader.workspace_id, sync_version=1, **reader.shared
                    )
                )
                continue
            items.append(
                normalize_page(
                    result, workspace_id=reader.workspace_id, sync_version=1, **reader.shared
                )
            )
            if reader.include_comments:
                items += await self._fetch_page_comments(
                    access_token=reader.access_token,
                    page_id=result["id"],
                    page_url=str(result.get("url") or ""),
                    **reader.shared,
                )
        return items, gone

    async def _list_scoped_items(
        self,
        reader: _Reader,
        state: dict[str, Any],
        page_ids: list[str],
        database_ids: list[str],
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], list[str], dict[str, Any] | None]:
        """The chosen pages, then each chosen database with the pages in it."""
        page_index, db_index = state["page_index"], int(state.get("db_index", 0))
        asked = state.get("db_cursor")
        items: list[NormalizedExternalItem] = []
        gone: list[str] = []
        token = reader.access_token

        async def chosen(path: str, item_id: str) -> bool:
            """Reads one chosen page or database; False when it is hidden or gone."""
            try:
                found = await self._get_json(access_token=token, path=path)
            except (ConnectorContentError, ConnectorPermissionError):
                gone.append(item_id)
                return False
            new_items, new_gone = await self._read(reader, [found])
            items.extend(new_items)
            gone.extend(new_gone)
            return not new_gone

        while page_index < len(page_ids) and len(items) < page_size:
            await chosen(f"/pages/{page_ids[page_index]}", page_ids[page_index])
            page_index += 1

        while db_index < len(database_ids) and len(items) < page_size:
            database_id = database_ids[db_index]
            if asked or await chosen(f"/databases/{database_id}", database_id):
                body: dict[str, Any] = {"page_size": page_size}
                if asked:
                    body["start_cursor"] = asked
                data = await self._post_json(
                    access_token=token, path=f"/databases/{database_id}/query", body=body
                )
                rows, trashed = await self._read(reader, results_of(data))
                items += rows
                gone += trashed
                asked = following_of(data, asked)
            if not asked:
                db_index += 1

        if page_index >= len(page_ids) and db_index >= len(database_ids):
            return items, gone, None
        return (
            items,
            gone,
            {
                "page_index": page_index,
                "db_index": db_index,
                "db_cursor": asked,
                "began": state["began"],
            },
        )

    async def _fetch_page_comments(
        self,
        *,
        access_token: str,
        page_id: str,
        page_url: str,
        organization_id: UUID,
        connection_id: UUID,
        external_source_id: UUID | None,
    ) -> list[NormalizedExternalItem]:
        try:
            comments = await self._all_results(
                access_token=access_token,
                path="/comments",
                params={"block_id": page_id, "page_size": MAX_PAGE_SIZE},
            )
        except (ConnectorContentError, ConnectorPermissionError):
            # Reading comments is a capability of its own that may be switched off.
            return []

        url = page_url or f"https://www.notion.so/{page_id.replace('-', '')}"
        return [
            normalize_comment(
                c,
                page_id=page_id,
                page_url=url,
                organization_id=organization_id,
                connection_id=connection_id,
                external_source_id=external_source_id,
                sync_version=1,
            )
            for c in comments
        ]


__all__ = ["NotionConnectorAdapter"]
