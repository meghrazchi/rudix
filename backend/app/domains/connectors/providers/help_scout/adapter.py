"""Help Scout adapter: Docs articles and, when chosen, conversations of shared inboxes.

``walk`` lists, ``docs`` decides who reads an article, ``conversations`` reads shared inboxes.
A list by page number can skip an entry while others are removed, so what was not listed is
read by id before it is removed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any, ClassVar
from uuid import UUID

import httpx

from app.domains.connectors.providers.help_scout.access import article_access, inbox_access
from app.domains.connectors.providers.help_scout.client import (
    HelpScoutClient,
    HelpScoutNotFoundError,
    helpscout_client,
)
from app.domains.connectors.providers.help_scout.config import (
    Settings,
    parse_keys,
    parse_settings,
)
from app.domains.connectors.providers.help_scout.conversations import (
    history_start,
    read_conversation,
    read_transcript,
)
from app.domains.connectors.providers.help_scout.directory import company, group_members, inboxes
from app.domains.connectors.providers.help_scout.docs import article_mode, is_id, read_article
from app.domains.connectors.providers.help_scout.normalizer import (
    ARTICLE,
    CONVERSATION,
    Scope,
    article_text,
    article_title,
    conversation_title,
)
from app.domains.connectors.providers.help_scout.registration import DOCS_SOURCE
from app.domains.connectors.providers.help_scout.walk import (
    Cursor,
    Walk,
    done,
    first_state,
    is_gone,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.sdk.models import ExternalSource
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


class HelpScoutConnectorAdapter(ConnectorProviderAdapter):
    listing_may_omit: ClassVar[bool] = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # An access token lasts two days and is to be used again; ids of users and inboxes.
        self._tokens: ScopedMemory[str] = ScopedMemory(ttl_seconds=12 * 3600)
        self._ids: ScopedMemory[frozenset[str]] = ScopedMemory(ttl_seconds=600)

    @asynccontextmanager
    async def _client(self, credential: Mapping[str, Any]) -> AsyncIterator[HelpScoutClient]:
        keys = parse_keys(credential)
        async with helpscout_client(keys, credential, self._tokens, self._transport) as client:
            yield client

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
        if cursor.get("phase") == "done":
            return ItemPage(items=[])
        _no_source(provider_source_id)
        settings = parse_settings(decrypted_credential)
        scope = _scope(organization_id, connection_id, external_source_id)
        async with self._client(decrypted_credential) as client:
            if cursor.get("phase") == "walk":
                state: Cursor = dict(cursor)
                if state.get("company") != await company(client):
                    # Going on would keep what the other account listed among the items.
                    raise ConnectorPermissionError(
                        "The Help Scout account changed during the sync. Start the sync again."
                    )
            else:
                state = first_state(settings, await company(client, fresh=True), {})
            found = await Walk(client, settings, scope, state, page_size, self._ids).step()
        if not state["queue"]:
            state = done(state)
        # The last cursor starts the next delta, so there is always one more, empty page.
        return ItemPage(items=found.items, next_cursor=state, has_more=True)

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
        _no_source(provider_source_id)
        settings = parse_settings(decrypted_credential)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        async with self._client(decrypted_credential) as client:
            running = state.get("phase") in ("walk", "confirm")
            account = await company(client, fresh=not running)
            known = state.get("known")
            # A cursor of another account says nothing about this one.
            if state.get("company") != account or not isinstance(known, dict):
                return DeltaPage(full_pass_needed=True)
            if not running:
                state = first_state(settings, account, known)
            walk = Walk(client, settings, scope, state, page_size, self._ids)
            found = await (walk.step() if state["phase"] == "walk" else walk.confirm())
        items = [DeltaItem(item.provider_item_id, item=item) for item in found.items]
        items += [DeltaItem(item_id, is_deleted=True) for item_id in found.gone]
        if state["phase"] == "walk" and not state["queue"]:
            before = state["before"]
            missing = sorted(set(before) - set(state["known"]))
            # A refused list is a clear answer, not a short one: its items are closed at once.
            revoked = [item_id for item_id in missing if before[item_id] in state["refused"]]
            items += [DeltaItem(item_id, permission_revoked=True) for item_id in revoked]
            rest = [item_id for item_id in missing if before[item_id] not in state["refused"]]
            if is_too_much_missing(len(rest), len(before) - len(revoked)):
                return DeltaPage(items=items, full_pass_needed=True)
            gone = [[item_id, before[item_id]] for item_id in rest]
            state.update(phase="confirm", gone=gone, before={}, closed=[], shut=[])
        if state["phase"] == "confirm" and not state["gone"]:
            state = done(state)
        return DeltaPage(items=items, next_cursor=state, has_more=state["phase"] != "done")

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        _no_source(provider_source_id)
        settings = parse_settings(decrypted_credential)
        since = history_start(settings)
        probes: dict[str, bool] = {}
        async with self._client(decrypted_credential) as client:
            return {
                item.provider_item_id
                for item in items
                if await is_gone(client, item.provider_item_id, settings, since, probes)
            }

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        kind, _, number = provider_item_id.partition(":")
        settings = parse_settings(decrypted_credential)
        article = kind == ARTICLE and settings.docs and is_id(number)
        talk = kind == CONVERSATION and number.isascii() and number.isdigit()
        if not (article or talk):
            return None
        async with self._client(decrypted_credential) as client:
            try:
                if article:
                    return await self._article(client, number)
                return await _conversation(client, int(number), settings)
            except HelpScoutNotFoundError as exc:
                raise ConnectorContentError("The Help Scout item no longer exists.") from exc

    async def _article(self, client: HelpScoutClient, number: str) -> Download | None:
        article = await read_article(client, number)
        if article is None:
            return None
        access = article_access(
            await article_mode(client, article, self._ids), await company(client)
        )
        return _download(article_title(article), article_text(article), access)

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        since = history_start(parse_settings(decrypted_credential))
        async with self._client(decrypted_credential) as client:
            return await group_members(client, group_ids, since)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        """The Docs articles and the shared inboxes. Both keys are tried here."""
        async with self._client(decrypted_credential) as client:
            try:
                await client.docs("/v1/collections", {"page": 1})
            except ConnectorContentError as exc:
                raise ConnectorPermissionError(
                    "Help Scout does not let this key list Docs collections."
                ) from exc
            rows = await inboxes(client)
        sources = [ExternalSource(DOCS_SOURCE, "Docs articles", "knowledge_base")]
        sources += [
            ExternalSource(
                f"inbox:{row['id']}",
                str(row.get("name") or "").strip() or f"Inbox {row['id']}",
                "inbox",
            )
            for row in rows
        ]
        wanted = (query or "").strip().casefold()
        return SourcePage([source for source in sources if wanted in source.name.casefold()])


async def _conversation(
    client: HelpScoutClient, number: int, settings: Settings
) -> Download | None:
    read = await read_conversation(client, number, settings)
    if read is None:
        return None
    row, inbox_id = read
    text = await read_transcript(client, row, settings)
    access = inbox_access(inbox_id, await company(client))
    return _download(conversation_title(row), text, access)


def _download(title: str, text: str, access: Any) -> Download:
    name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
    return Download(text.encode("utf-8"), f"{name}.txt", "text/plain", access)


def _no_source(provider_source_id: str | None) -> None:
    if provider_source_id:
        # Going on would sync everything that is chosen for a part of it.
        raise ConnectorPermissionError("Help Scout connections have no separate sources.")


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )
