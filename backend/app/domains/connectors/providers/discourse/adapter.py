"""Discourse adapter: the topics of the chosen categories of one forum."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.discourse.categories import (
    Category,
    all_categories,
    read_category,
)
from app.domains.connectors.providers.discourse.client import (
    DiscourseClient,
    discourse_client,
)
from app.domains.connectors.providers.discourse.config import (
    Settings,
    parse_account,
    parse_settings,
)
from app.domains.connectors.providers.discourse.directory import Directory, read_groups
from app.domains.connectors.providers.discourse.normalizer import (
    Scope,
    build_item,
    title_of,
    topic_text,
)
from app.domains.connectors.providers.discourse.topics import open_topic, read_posts
from app.domains.connectors.providers.discourse.walker import (
    CONFIRM,
    DONE,
    MAX_READS,
    MAX_REQUESTS,
    Cursor,
    Found,
    find_gone,
    recheck,
    start,
    to_review,
    walk,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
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


class DiscourseConnectorAdapter(ConnectorProviderAdapter):
    # Topic lists are paged by number and may hide muted topics from the API user.
    listing_may_omit = True
    download_needs_metadata = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        # Text read while listing, so that the download does not read it all again.
        self._texts: ScopedMemory[str] = ScopedMemory(max_entries=50)
        self._directories: ScopedMemory[Directory] = ScopedMemory(max_entries=4, ttl_seconds=600)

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
        settings = parse_settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        async with discourse_client(settings.account, self._transport) as client:
            await client.require_admin()
            if state and state.get("site") != settings.account.site:
                # Going on would keep what the other forum listed among the items of this pass.
                raise ConnectorPermissionError(
                    "The Discourse forum changed during the sync. Start the sync again."
                )
            if state.get("chosen") != list(settings.categories):
                state = start(settings, {})
            found, state = await walk(client, settings, state, page_size)
        items = self._items(scope, settings, decrypted_credential, found)
        if state["index"] >= len(settings.categories):
            state = _done(state)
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
        settings = parse_settings(decrypted_credential, provider_source_id)
        if not isinstance(cursor.get("known"), dict) or cursor.get("site") != settings.account.site:
            return DeltaPage(full_pass_needed=True)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        changes: list[DeltaItem] = []
        async with discourse_client(settings.account, self._transport) as client:
            await client.require_admin()
            same = state.get("chosen") == list(settings.categories)
            if state.get("phase", DONE) == DONE or not same:
                state = start(settings, state["known"], str(state.get("reviewed") or ""))
            if state["phase"] == CONFIRM:
                changes, state = await self._confirm(
                    client, settings, scope, decrypted_credential, state, page_size
                )
            else:
                found, state = await walk(client, settings, state, page_size)
                items = self._items(scope, settings, decrypted_credential, found)
                changes = [DeltaItem(item.provider_item_id, item=item) for item in items]
                if state["index"] >= len(settings.categories):
                    known, seen = state["known"], state["seen"]
                    missing = sorted(set(known) - set(seen))
                    refused = {str(number) for number in state["refused"]}
                    # A refusal is a clear answer, not a short list: closed at once.
                    revoked = [key for key in missing if known[key].split("|")[3] in refused]
                    changes += [DeltaItem(key, permission_revoked=True) for key in revoked]
                    missing = [key for key in missing if key not in set(revoked)]
                    if is_too_much_missing(len(missing), len(known) - len(revoked)):
                        return DeltaPage(items=changes, full_pass_needed=True)
                    review = to_review(known, seen, state["reviewed"])
                    state = {**state, "phase": CONFIRM, "ask": missing + review}
                    state["reviewed"] = review[-1] if review else ""
        if state["phase"] == CONFIRM and not state["ask"]:
            state = _done(state)
        return DeltaPage(items=changes, next_cursor=state, has_more=state["phase"] != DONE)

    async def _confirm(
        self,
        client: DiscourseClient,
        settings: Settings,
        scope: Scope,
        credential: dict,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[DeltaItem], Cursor]:
        """Asks by id for topics the lists did not show, and for a share of the others."""
        seen = dict(state["seen"])
        changes: list[DeltaItem] = []
        found: list[Found] = []
        categories: dict[int, Category | None] = {}
        asked = 0
        for key in state["ask"][: max(1, min(page_size, MAX_READS))]:
            if client.requests >= MAX_REQUESTS:
                break
            asked += 1
            prior = seen.pop(key, state["known"][key])
            entry, kept = await recheck(client, settings, key, prior, categories)
            if kept is None:
                changes.append(DeltaItem(key, is_deleted=True))
                continue
            seen[key] = kept
            if entry is not None:
                found.append(entry)
        items = self._items(scope, settings, credential, found)
        changes += [DeltaItem(item.provider_item_id, item=item) for item in items]
        return changes, {**state, "ask": state["ask"][asked:], "seen": seen}

    def _items(
        self, scope: Scope, settings: Settings, credential: dict, found: list[Found]
    ) -> list[NormalizedExternalItem]:
        items = []
        for entry in found:
            item = build_item(
                scope,
                settings.account,
                entry.category.access,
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
        account = parse_account(decrypted_credential)
        site, _, number = provider_item_id.partition(":")
        if site != account.site or not number.isdecimal():
            return None
        text = self._texts.pop(decrypted_credential, provider_item_id)
        # Only the very text that was listed; otherwise it is read again, which is newer.
        if text is not None and hash_text(text) == (metadata or {}).get("text_hash"):
            return text.encode("utf-8"), _filename(text, int(number)), "text/plain"
        chosen = parse_settings(decrypted_credential).categories
        async with discourse_client(account, self._transport) as client:
            await client.require_admin()
            try:
                topic = await open_topic(client, int(number))
                if topic is None or topic.category not in chosen:
                    raise ConnectorContentError("The topic can no longer be read.")
                category = await read_category(client, account, topic.category)
                if category is None:
                    raise ConnectorContentError("The category can no longer be read.")
                posts = await read_posts(client, topic)
            except ConnectorPermissionError as exc:
                raise ConnectorContentError("The topic can no longer be read.") from exc
        if not posts and not topic.truncated:
            raise ConnectorContentError("The topic has no posts to read.")
        text = topic_text(topic.row, int(number), category.name, posts, truncated=topic.truncated)
        name = _filename(text, int(number))
        return Download(text.encode("utf-8"), name, "text/plain", category.access)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = parse_settings(decrypted_credential, provider_source_id)
        async with discourse_client(settings.account, self._transport) as client:
            await client.require_admin()
            return await find_gone(client, settings, [item.provider_item_id for item in items])

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        account = parse_account(decrypted_credential)
        async with discourse_client(account, self._transport) as client:
            await client.require_admin()
            return await read_groups(
                client, account, group_ids, decrypted_credential, self._directories
            )

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        account = parse_account(decrypted_credential)
        async with discourse_client(account, self._transport) as client:
            await client.require_admin()
            rows = await all_categories(client)
        wanted = (query or "").strip().lower()
        rows = [(number, name) for number, name in rows if wanted in name.lower()]
        begin = int(cursor) if cursor and cursor.isdecimal() else 0
        end = begin + max(1, page_size)
        sources = [
            ExternalSource(
                provider_source_id=str(number),
                name=name,
                source_type="category",
                url=f"{account.web_root}/c/{number}",
            )
            for number, name in rows[begin:end]
        ]
        return SourcePage(sources, str(end) if end < len(rows) else None)


def _filename(text: str, number: int) -> str:
    title = text.partition("\n")[0] or title_of({}, number)
    return "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100] + ".txt"


def _done(state: Cursor) -> Cursor:
    kept = {name: state[name] for name in ("site", "chosen", "reviewed")}
    return {"phase": DONE, "known": state["seen"], **kept}


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )
