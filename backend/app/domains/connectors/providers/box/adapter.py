"""Box adapter.

Full-pass cursor: ``{phase: "full", cfg, pos, started, roots, chain, stack}``.
Delta cursor: ``{phase: "delta", cfg, pos, read_at, full_at, chunks}``.

The engine takes a full pass only when no cursor is stored. A delta that cannot be trusted
(old or refused stream position, changed settings, folder or collaboration changes, or the
last full pass being a day old) returns ``full_pass_needed``.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.box import delta
from app.domains.connectors.providers.box.access import own_account, parse_time
from app.domains.connectors.providers.box.client import BoxClient, BoxRequestError
from app.domains.connectors.providers.box.collaborations import read_group
from app.domains.connectors.providers.box.config import (
    MIME_TYPES,
    BoxConfig,
    is_box_id,
    limits,
    parse_config,
)
from app.domains.connectors.providers.box.normalizer import SyncScope
from app.domains.connectors.providers.box.session import FolderMemory, Session
from app.domains.connectors.providers.box.walk import walk_step
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaPage,
    ItemPage,
    SourcePage,
)

# Box keeps user events for two weeks to two months.
MAX_POSITION_AGE = timedelta(days=13)
# Catches expired collaborations and changes the event stream does not report.
FULL_PASS_EVERY = timedelta(hours=24)
# A stream that never runs dry continues in the next run.
_MAX_CHUNKS_PER_RUN = 500


class BoxConnectorAdapter(ConnectorProviderAdapter):
    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._folders: FolderMemory = ScopedMemory(max_entries=2000, ttl_seconds=600)

    def _client(self, credential: dict[str, Any]) -> BoxClient:
        token = str(credential.get("access_token") or "")
        return BoxClient(token, transport=self._transport)

    def _session(
        self,
        client: BoxClient,
        config: BoxConfig,
        organization_id: str,
        connection_id: str,
        external_source_id: str | None,
        credential: dict[str, Any],
        run: str,
    ) -> Session:
        scope = SyncScope(
            organization_id=UUID(organization_id),
            connection_id=UUID(connection_id),
            external_source_id=UUID(external_source_id) if external_source_id else None,
        )
        return Session(client, config, scope, self._folders, credential, run)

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
        async with self._client(decrypted_credential) as client:
            if not cursor:
                return await self._start_full_pass(client, config)
            if cursor.get("phase") != "full" or cursor.get("cfg") != config.fingerprint():
                raise ConnectorProviderUnavailableError(
                    "Box full pass cursor does not match the settings"
                )
            state = {
                **cursor,
                "roots": list(cursor["roots"]),
                "stack": [[f[0], f[1], list(f[2])] for f in cursor["stack"]],
            }
            session = self._session(
                client,
                config,
                organization_id,
                connection_id,
                external_source_id,
                decrypted_credential,
                state["started"],
            )
            items = await walk_step(session, state, limit=max(1, min(page_size, 100)))
        has_more = bool(state["stack"] or state["roots"])
        return ItemPage(items=items, next_cursor=state if has_more else None, has_more=has_more)

    async def _start_full_pass(self, client: BoxClient, config: BoxConfig) -> ItemPage:
        """An empty first page. The event position is taken before anything is listed."""
        try:
            _, position = await delta.stream_position(client, "now")
        except (ConnectorPermissionError, BoxRequestError):
            position = ""  # No events for this token: every delta asks for a full pass.
        state = {
            "phase": "full",
            "cfg": config.fingerprint(),
            "pos": position,
            "started": datetime.now(UTC).isoformat(),
            "roots": list(config.folder_ids),
            "chain": [],
            "stack": [],
        }
        return ItemPage(items=[], next_cursor=state, has_more=True)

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
        now = datetime.now(UTC)
        first = cursor.get("phase") == "full"
        read_at = parse_time(cursor.get("started" if first else "read_at"))
        full_at = parse_time(cursor.get("started" if first else "full_at"))
        position = str(cursor.get("pos") or "")
        if (
            cursor.get("cfg") != config.fingerprint()
            or not position
            or read_at is None
            or full_at is None
            or now - read_at > MAX_POSITION_AGE
            or now - full_at > FULL_PASS_EVERY
        ):
            return DeltaPage(full_pass_needed=True)
        async with self._client(decrypted_credential) as client:
            try:
                events, following = await delta.stream_position(client, position)
            except (ConnectorPermissionError, BoxRequestError):
                return DeltaPage(full_pass_needed=True)
            if events and following == position:
                raise ConnectorProviderUnavailableError("Box repeated an event position")
            changes = delta.classify(events)
            if changes.needs_full_pass:
                return DeltaPage(full_pass_needed=True)
            session = self._session(
                client,
                config,
                organization_id,
                connection_id,
                external_source_id,
                decrypted_credential,
                f"delta:{now.isoformat()}",
            )
            items = [await delta.file_change(session, file_id) for file_id in changes.file_ids]
        chunks = 0 if first else int(cursor.get("chunks", 0))
        has_more = bool(events) and chunks + 1 < _MAX_CHUNKS_PER_RUN
        next_cursor = {
            "phase": "delta",
            "cfg": config.fingerprint(),
            "pos": following,
            "read_at": now.isoformat(),
            "full_at": full_at.isoformat(),
            "chunks": chunks + 1 if has_more else 0,
        }
        return DeltaPage(items=items, next_cursor=next_cursor, has_more=has_more)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        kind, _, file_id = provider_item_id.partition(":")
        if kind != "file" or not is_box_id(file_id):
            return None
        types, max_bytes = limits(decrypted_credential)
        async with self._client(decrypted_credential) as client:
            entry = await client.get(f"/files/{file_id}", {"fields": "name,size"})
            name = str(entry.get("name") or "")
            config = BoxConfig(folder_ids=(), file_types=types, max_bytes=max_bytes)
            extension = config.extension(name)
            if extension is None:
                return None
            size = entry.get("size")
            if not isinstance(size, int) or size > max_bytes:
                raise ConnectorContentError("Box file is larger than the limit")
            content = await client.download(file_id, max_bytes=max_bytes)
        return content, name, MIME_TYPES[extension]

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        async with self._client(decrypted_credential) as client:
            groups = [await read_group(client, group_id) for group_id in group_ids]
        return [group for group in groups if group is not None]

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        async with self._client(decrypted_credential) as client:
            return own_account(await client.get("/users/me", {"fields": "type,id,status"}))

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """Top-level folders, or folders whose name matches ``query``."""
        limit = max(1, min(page_size, 100))
        async with self._client(decrypted_credential) as client:
            if query and query.strip():
                offset = int(cursor) if cursor and is_box_id(cursor) else 0
                data = await client.get(
                    "/search",
                    {
                        "query": query.strip(),
                        "type": "folder",
                        "content_types": "name",
                        "fields": "type,id,name",
                        "limit": limit,
                        "offset": offset,
                    },
                )
                entries = data.get("entries") or []
                end = offset + len(entries)
                total = data.get("total_count")
                more = bool(entries) and isinstance(total, int) and end < total
                following = str(end) if more else None
            else:
                entries, following = await client.marker_page(
                    "/folders/0/items", fields="type,id,name", limit=limit, marker=cursor or ""
                )
        sources = [
            ExternalSource(
                provider_source_id=entry["id"],
                name=str(entry.get("name") or "").strip() or f"Folder {entry['id']}",
                source_type="folder",
                url=f"https://app.box.com/folder/{entry['id']}",
            )
            for entry in entries
            if isinstance(entry, dict)
            and entry.get("type") == "folder"
            and is_box_id(entry.get("id"))
        ]
        return SourcePage(sources=sources, next_cursor=following)
