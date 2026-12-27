"""Gong adapter: the transcripts of the calls of one workspace."""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from datetime import UTC, datetime
from uuid import UUID

import httpx

from app.domains.connectors.providers.gong.access import Directory, Rule, user_id_of
from app.domains.connectors.providers.gong.client import GongClient, GongRefusedError
from app.domains.connectors.providers.gong.config import (
    GongConfig,
    GongSignIn,
    parse_config,
    read_sign_in,
)
from app.domains.connectors.providers.gong.library import TranscriptLibrary
from app.domains.connectors.providers.gong.normalizer import (
    has_speech,
    normalize,
    started,
)
from app.domains.connectors.providers.gong.state import SyncState
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    ItemPage,
    SourcePage,
)

# A step goes on over months without calls, but ends inside the time for one call.
_MAX_REQUESTS = 6
_MAX_RESETS = 3
# Transcripts read together: many in a full pass, few when only some calls are new.
_FULL_BATCH = 20
_DELTA_BATCH = 5


def now() -> datetime:
    return datetime.now(UTC)


def _scope(sign_in: GongSignIn, config: GongConfig) -> str:
    material = f"{sign_in.base}\n{config.workspace}\n{config.history_months}"
    return hashlib.sha256(material.encode()).hexdigest()[:16]


class GongAdapter(ConnectorProviderAdapter):
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._library = TranscriptLibrary()
        # The people and profiles of a workspace, for the groups of one run.
        self._directories: ScopedMemory[Directory] = ScopedMemory(max_entries=20, ttl_seconds=600)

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
        config, sign_in = parse_config(decrypted_credential), read_sign_in(decrypted_credential)
        state = SyncState.from_cursor(cursor)
        async with GongClient(sign_in, self._transport) as client:
            if state is None or state.scope != _scope(sign_in, config):
                await _check_workspace(client, config)
                state = SyncState.whole(_scope(sign_in, config), now(), config.history_months)
            # The last page is empty, so that its cursor, which the engine keeps for the next
            # run, holds every recent call.
            if state.done:
                return ItemPage(items=[])
            items = await _step(client, config, state, organization_id, connection_id)
        self._listed(decrypted_credential, items, _FULL_BATCH)
        return ItemPage(items=items, next_cursor=state.to_cursor(), has_more=True)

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
        config, sign_in = parse_config(decrypted_credential), read_sign_in(decrypted_credential)
        state = SyncState.from_cursor(cursor)
        async with GongClient(sign_in, self._transport) as client:
            if state is None or state.done:
                await _check_workspace(client, config)
            if state is None or state.scope != _scope(sign_in, config):
                return DeltaPage(next_cursor=dict(cursor), full_pass_needed=True)
            if state.done:
                state = state.recent(now())
            items = await _step(client, config, state, organization_id, connection_id)
        self._listed(decrypted_credential, items, _DELTA_BATCH)
        changes = [DeltaItem(provider_item_id=item.provider_item_id, item=item) for item in items]
        look_again = False
        if state.done:
            gone, look_again = state.take_gone()
            changes += [DeltaItem(provider_item_id=call, is_deleted=True) for call in gone]
        return DeltaPage(
            items=changes,
            next_cursor=state.to_cursor(),
            has_more=not state.done,
            full_pass_needed=state.done and (look_again or state.full_pass_is_due(now())),
        )

    def _listed(
        self, credential: dict, items: Sequence[NormalizedExternalItem], batch: int
    ) -> None:
        self._library.listed(credential, [item.provider_item_id for item in items], batch)
        # Every run reads the people anew.
        self._directories.pop(credential, "directory")

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        """The transcript with its readers; None while Gong has none, then it is tried again
        whenever the call is listed."""
        if user_id_of(provider_item_id) is None:
            raise ConnectorContentError("This is not a Gong call.")
        config = parse_config(decrypted_credential)
        async with GongClient(read_sign_in(decrypted_credential), self._transport) as client:
            return await self._library.read(
                client, decrypted_credential, config.workspace, provider_item_id
            )

    async def fetch_group_members(
        self, *, group_ids: Sequence[str], decrypted_credential: dict
    ) -> list[GroupMembers]:
        config, sign_in = parse_config(decrypted_credential), read_sign_in(decrypted_credential)
        directory = self._directories.get(decrypted_credential, "directory")
        if directory is None or directory.workspace != config.workspace:
            async with GongClient(sign_in, self._transport) as client:
                directory = await _read_directory(client, config.workspace)
            self._directories.put(decrypted_credential, "directory", directory)
        return [directory.group(group_id) for group_id in group_ids]

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The workspaces of the company; Gong sends them all at once."""
        async with GongClient(read_sign_in(decrypted_credential), self._transport) as client:
            workspaces = await client.workspaces()
        wanted = (query or "").strip().lower()
        found = [
            ExternalSource(
                provider_source_id=workspace_id,
                name=str(row.get("name") or "").strip() or "Workspace",
                source_type="workspace",
            )
            for row in workspaces
            if (workspace_id := user_id_of(row.get("id")))
        ]
        return SourcePage(sources=[source for source in found if wanted in source.name.lower()])


async def _check_workspace(client: GongClient, config: GongConfig) -> None:
    """Gong answers "no calls" for a workspace that is gone: that must not empty the source."""
    if config.workspace not in {row.get("id") for row in await client.workspaces()}:
        raise ConnectorPermissionError("The chosen Gong workspace does not exist any more.")


async def _step(
    client: GongClient,
    config: GongConfig,
    state: SyncState,
    organization_id: str,
    connection_id: str,
) -> list[NormalizedExternalItem]:
    """The next calls; sets ``state.done`` after the last ones."""
    items: dict[str, NormalizedExternalItem] = {}
    for _ in range(_MAX_REQUESTS):
        first, last = state.window()
        try:
            calls, token = await client.list_calls(
                workspace=config.workspace, first=first, last=last, cursor=state.token
            )
        except GongRefusedError as exc:
            if state.token is None:
                raise
            if state.resets >= _MAX_RESETS:
                raise ConnectorProviderUnavailableError("The Gong list keeps expiring.") from exc
            # A pause can be longer than a cursor lives: read this window again.
            state.resets, state.token = state.resets + 1, None
            continue
        state.advance(token)
        days = {}
        for call in calls:
            if not has_speech(call):
                continue
            item = normalize(
                call,
                workspace=config.workspace,
                organization_id=UUID(organization_id),
                connection_id=UUID(connection_id),
            )
            items[item.provider_item_id] = item
            if moment := started(call):
                days[item.provider_item_id] = moment.date().isoformat()
        state.remember(days)
        if items or state.done:
            break
    return list(items.values())


async def _read_directory(client: GongClient, workspace: str) -> Directory:
    users = await client.users()
    rules = [
        Rule.of(profile, await client.profile_users(str(profile.get("id") or "")))
        for profile in await client.permission_profiles(workspace)
    ]
    return Directory.of(workspace, users, rules)
