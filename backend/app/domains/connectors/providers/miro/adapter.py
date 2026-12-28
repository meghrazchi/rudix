"""Miro adapter.

Cursor of a pass: see ``walk.py``. Between passes: ``{phase: "done", cfg, seen}``.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.miro import groups
from app.domains.connectors.providers.miro.access import board_access, own_account
from app.domains.connectors.providers.miro.boards import (
    is_gone,
    open_board,
    read_file,
    read_items,
)
from app.domains.connectors.providers.miro.client import MiroClient
from app.domains.connectors.providers.miro.config import (
    MiroConfig,
    is_number,
    parse_config,
    team_id_of,
)
from app.domains.connectors.providers.miro.discovery import find_boards
from app.domains.connectors.providers.miro.normalizer import (
    SyncScope,
    board_document,
    sections,
)
from app.domains.connectors.providers.miro.walk import is_finished, new_state, step
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
    SourcePage,
)


def _scope(organization_id: str, connection_id: str, source_id: str | None) -> SyncScope:
    return SyncScope(
        UUID(organization_id), UUID(connection_id), UUID(source_id) if source_id else None
    )


async def _content(
    client: MiroClient, config: MiroConfig, board: dict[str, Any], kind: str, item_id: str
) -> tuple[bytes, str, str] | None:
    if kind == "file":
        return await read_file(client, config, board["id"], item_id)
    found, cut = await read_items(client, board["id"])
    text = board_document(board, sections(found), cut=cut)
    return text.encode(), "miro-board.txt", "text/plain"


def _done(state: dict[str, Any]) -> dict[str, Any]:
    return {"phase": "done", "cfg": state["cfg"], "seen": state["seen"]}


class MiroConnectorAdapter(ConnectorProviderAdapter):
    # A board whose content cannot be read now names no files: missing ones are read by id.
    listing_may_omit = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._directory: groups.DirectoryMemory = groups.DirectoryMemory(
            max_entries=20, ttl_seconds=300
        )

    def _client(self, credential: dict[str, Any]) -> MiroClient:
        return MiroClient(str(credential.get("access_token") or ""), transport=self._transport)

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
        config = parse_config(decrypted_credential, provider_source_id)
        if cursor and cursor.get("cfg") != config.fingerprint():
            # Items already seen in this run may no longer be chosen.
            raise ConnectorContentError(
                "The Miro settings changed during the sync. The next one uses the new settings."
            )
        if cursor.get("phase") == "done":
            # The engine keeps the cursor of the last request: this one names what was seen.
            return ItemPage(items=[])
        state = copy.deepcopy(cursor) if cursor else new_state("full", config)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._client(decrypted_credential) as client:
            items = await step(client, config, scope, state)
        following = _done(state) if is_finished(state, config) else state
        return ItemPage(items=items, next_cursor=following, has_more=True)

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
        config = parse_config(decrypted_credential, provider_source_id)
        phase = cursor.get("phase")
        if cursor.get("cfg") != config.fingerprint() or phase not in ("done", "delta"):
            return DeltaPage(full_pass_needed=True)
        if phase == "done":
            state = new_state("delta", config)
            state["known"] = list(cursor["seen"])
        else:
            state = copy.deepcopy(cursor)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._client(decrypted_credential) as client:
            found = await step(client, config, scope, state)
        items = [DeltaItem(item.provider_item_id, item=item) for item in found]
        if not is_finished(state, config):
            return DeltaPage(items=items, next_cursor=state, has_more=True)
        missing = sorted(set(state["known"]).difference(state["seen"]))
        if is_too_much_missing(len(missing), len(state["known"])):
            return DeltaPage(items=items, full_pass_needed=True)
        items += [DeltaItem(item_id, is_deleted=True) for item_id in missing]
        return DeltaPage(items=items, next_cursor=_done(state))

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        config = parse_config(decrypted_credential, provider_source_id)
        asked = [item.provider_item_id for item in items]
        async with self._client(decrypted_credential) as client:
            return {item_id for item_id in asked if await is_gone(client, config, item_id)}

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        config: MiroConfig = parse_config(decrypted_credential)
        kind, _, rest = provider_item_id.partition(":")
        board_id, _, item_id = rest.partition(":")
        if board_id not in config.boards or kind not in ("board", "file"):
            return None
        if kind == "file" and (not config.include_documents or not is_number(item_id)):
            return None
        async with self._client(decrypted_credential) as client:
            board = await open_board(client, config, board_id)
            if board is None:
                raise ConnectorContentError("The Miro board cannot be opened any more.")
            try:
                content = await _content(client, config, board, kind, item_id)
            except ConnectorPermissionError as exc:
                # About this item only: the run goes on.
                raise ConnectorContentError("A Miro item cannot be read.") from exc
        if content is None:
            return None
        return Download(*content, access=board_access(board, config.team_id))

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        team_id = team_id_of(decrypted_credential)
        async with self._client(decrypted_credential) as client:
            return await groups.group_members(
                client,
                group_ids,
                team_id=team_id,
                memory=self._directory,
                credential=decrypted_credential,
            )

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        team_id = team_id_of(decrypted_credential)
        async with self._client(decrypted_credential) as client:
            return own_account(await client.get("/v1/oauth-token"), team_id)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        team_id = team_id_of(decrypted_credential)
        async with self._client(decrypted_credential) as client:
            return await find_boards(client, team_id, query, cursor, page_size)
