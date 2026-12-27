"""Stack Overflow Internal adapter: questions, articles and collections of one team."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.stack_overflow.access import (
    members,
    members_group_id,
    team_access,
)
from app.domains.connectors.providers.stack_overflow.client import (
    StackClient,
    StackNotFoundError,
    stack_client,
)
from app.domains.connectors.providers.stack_overflow.config import (
    Settings,
    parse_account,
    parse_settings,
)
from app.domains.connectors.providers.stack_overflow.content import PATHS, read_row, read_text
from app.domains.connectors.providers.stack_overflow.directory import read_users, require_admin
from app.domains.connectors.providers.stack_overflow.normalizer import (
    Scope,
    build_item,
    title_of,
)
from app.domains.connectors.providers.stack_overflow.walker import (
    CONFIRM,
    DONE,
    MAX_READS,
    Cursor,
    Found,
    kinds_of,
    start,
    still_there,
    walk,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
)


class StackOverflowConnectorAdapter(ConnectorProviderAdapter):
    # Lists are paged by number, so an item can slip past while others are deleted.
    listing_may_omit = True
    download_needs_metadata = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # Text read while listing, so that the download does not read it all again.
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=50)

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
        if cursor.get("phase") == DONE:
            return ItemPage(items=[])
        settings = _settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        async with stack_client(settings.account, self._transport) as client:
            # The numbers another team has used say nothing about this one.
            if state.get("team") != members_group_id(settings.account):
                await require_admin(client)
                state = start(settings, {})
            found, state = await walk(client, settings, state, page_size)
        items = self._items(scope, settings, decrypted_credential, found)
        if state["phase"] not in kinds_of(settings):
            state = _done(settings, state["seen"])
        return ItemPage(items=items, next_cursor=state, has_more=True)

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
        if not isinstance(cursor.get("known"), dict):
            return DeltaPage(full_pass_needed=True)
        settings = _settings(decrypted_credential, provider_source_id)
        # What was known of another team says nothing about this one.
        if cursor.get("team") != members_group_id(settings.account):
            return DeltaPage(full_pass_needed=True)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        changes: list[DeltaItem] = []
        async with stack_client(settings.account, self._transport) as client:
            if state.get("phase", DONE) == DONE:
                await require_admin(client)
                state = start(settings, state["known"])
            if state["phase"] == CONFIRM:
                changes, state = await self._confirm(client, settings, state, page_size)
            else:
                found, state = await walk(client, settings, state, page_size)
                items = self._items(scope, settings, decrypted_credential, found)
                changes = [DeltaItem(item.provider_item_id, item=item) for item in items]
                if state["phase"] not in kinds_of(settings):
                    missing = sorted(set(state["known"]) - set(state["seen"]))
                    if is_too_much_missing(len(missing), len(state["known"])):
                        return DeltaPage(items=changes, full_pass_needed=True)
                    # "known" stays, so that a restart in this phase is accepted as a delta.
                    state = {**state, "phase": CONFIRM, "missing": missing, "known": {}}
        if state["phase"] == CONFIRM and not state["missing"]:
            state = _done(settings, state["seen"])
        return DeltaPage(items=changes, next_cursor=state, has_more=state["phase"] != DONE)

    async def _confirm(
        self, client: StackClient, settings: Settings, state: Cursor, page_size: int
    ) -> tuple[list[DeltaItem], Cursor]:
        """Ask by id for items the lists did not show."""
        share = max(1, min(page_size, MAX_READS))
        seen = dict(state["seen"])
        removed: list[DeltaItem] = []
        for key in state["missing"][:share]:
            try:
                keep = await still_there(client, settings, key)
            except (ConnectorPermissionError, ConnectorContentError):
                keep = True  # refused or too large to read, so not known to be gone
            if keep:
                # Kept, and read again by the next delta.
                seen[key] = ""
            else:
                removed.append(DeltaItem(key, is_deleted=True))
        following = {**state, "missing": state["missing"][share:], "seen": seen}
        return removed, following

    def _items(
        self,
        scope: Scope,
        settings: Settings,
        credential: dict,
        found: list[Found],
    ) -> list[NormalizedExternalItem]:
        access = team_access(settings.account)
        items = []
        for entry in found:
            item = build_item(
                scope,
                settings.account,
                access,
                entry.kind,
                entry.row,
                text_hash=entry.text_hash,
            )
            if entry.text is not None:
                self._texts.put(credential, item.provider_item_id, entry.text)
            items.append(item)
        return items

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
        metadata: dict[str, Any] | None = None,
    ) -> tuple[bytes, str, str] | None:
        kind, _, number = provider_item_id.partition(":")
        if kind not in PATHS or not number.isdecimal():
            return None
        settings = parse_settings(decrypted_credential)
        # Switched off since the listing.
        if kind not in kinds_of(settings):
            return None
        text = self._texts.pop(decrypted_credential, provider_item_id)
        # Only the very text that was listed; otherwise it is read again, which is newer.
        if text is None or hash_text(text) != (metadata or {}).get("text_hash"):
            async with stack_client(settings.account, self._transport) as client:
                try:
                    row = await read_row(client, kind, int(number))
                    if row is None:
                        return None
                    text = await read_text(client, kind, row)
                except (StackNotFoundError, ConnectorPermissionError) as exc:
                    raise ConnectorContentError("The item can no longer be read.") from exc
        title = text.partition("\n")[0] or title_of(kind, {"id": number})
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
        # Named again: an item of the team before this one never opens with the text of this one.
        access = team_access(settings.account)
        return Download(text.encode("utf-8"), f"{name}.txt", "text/plain", access)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = _settings(decrypted_credential, provider_source_id)
        gone: set[str] = set()
        async with stack_client(settings.account, self._transport) as client:
            for item in items:
                try:
                    if not await still_there(client, settings, item.provider_item_id):
                        gone.add(item.provider_item_id)
                except (ConnectorPermissionError, ConnectorContentError):
                    continue  # refused or too large to read, so not known to be gone
        return gone

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        account = parse_account(decrypted_credential)
        current = members_group_id(account)
        # A group of a team that is not connected any more has nobody in it.
        groups = [GroupMembers(group_id=name) for name in group_ids if name != current]
        if current in group_ids:
            async with stack_client(account, self._transport) as client:
                try:
                    rows = await read_users(client)
                except (ConnectorPermissionError, ConnectorContentError):
                    return groups  # unreadable: the stored members stay, then expire
            groups.append(GroupMembers(group_id=current, members=members(rows)))
        return groups


def _done(settings: Settings, known: dict[str, str]) -> Cursor:
    return {"phase": DONE, "known": known, "team": members_group_id(settings.account)}


def _settings(credential: dict, provider_source_id: str | None) -> Settings:
    if provider_source_id:
        # Going on would sync the whole team for a part of it.
        raise ConnectorPermissionError("Stack Overflow connections have no separate sources.")
    return parse_settings(credential)


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )
