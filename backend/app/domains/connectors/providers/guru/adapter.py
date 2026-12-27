"""Guru adapter: the published cards of the chosen collections.

Guru has no list of changes and permission changes do not touch a card, so every run walks
the whole card list. A delta compares it with the ids in the cursor and reads each missing
card by id before reporting it deleted.

A cursor is ``{"phase", "token", "known", "before", "gone"}``. ``done`` starts a new delta.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.guru.access import PRIVATE
from app.domains.connectors.providers.guru.client import GuruNotFoundError, guru_client
from app.domains.connectors.providers.guru.config import Settings, parse_account, parse_settings
from app.domains.connectors.providers.guru.normalizer import (
    Scope,
    card_item,
    card_text,
    card_title,
)
from app.domains.connectors.providers.guru.reader import UNREADABLE, Reader, valid_id, wanted
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderAdapter,
    ConnectorProviderUnavailableError,
    DeltaItem,
    DeltaPage,
    Download,
    ItemPage,
    MissingItem,
    SourcePage,
)

MAX_IDS = 50_000
# Card pages of one call while none of them has a card of a chosen collection.
MAX_REQUESTS = 10
# Missing cards one delta page reads by id.
MAX_CHECKS = 20
_SEARCH = "/search/cardmgr"

Cursor = dict[str, Any]


class GuruConnectorAdapter(ConnectorProviderAdapter):
    # The card list is a search, which is not a complete inventory.
    listing_may_omit = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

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
        settings = parse_settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        state = dict(cursor) if cursor.get("phase") == "cards" else _start([])
        async with guru_client(settings.account, self._transport) as client:
            reader = Reader(client)
            await reader.require_collections(settings)
            items, state = await _walk(reader, scope, settings, state, page_size)
        if state["token"] is None:
            state = _done(state["known"])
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
        scope = _scope(organization_id, connection_id, external_source_id)
        state = dict(cursor)
        if state.get("phase") not in ("cards", "closing"):
            state = _start(list(state.get("known", [])))
        changes: list[DeltaItem] = []
        async with guru_client(settings.account, self._transport) as client:
            reader = Reader(client)
            await reader.require_collections(settings)
            if state["phase"] == "cards":
                items, state = await _walk(reader, scope, settings, state, page_size)
                changes = [DeltaItem(item.provider_item_id, item=item) for item in items]
                if state["token"] is None:
                    gone = sorted(set(state["before"]) - set(state["known"]))
                    if is_too_much_missing(len(gone), len(state["before"])):
                        return DeltaPage(items=changes, full_pass_needed=True)
                    state = {"phase": "closing", "gone": gone, "known": state["known"]}
            else:
                checked, rest = state["gone"][:MAX_CHECKS], state["gone"][MAX_CHECKS:]
                kept: list[str] = []
                for card_id in checked:
                    if await _is_gone(reader, settings, card_id):
                        changes.append(DeltaItem(card_id, is_deleted=True))
                    else:
                        kept.append(card_id)
                state = {**state, "gone": rest, "known": _add_ids(state["known"], kept)}
        if state["phase"] == "closing" and not state["gone"]:
            return DeltaPage(items=changes, next_cursor=_done(state["known"]))
        return DeltaPage(items=changes, next_cursor=state, has_more=True)

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        card_id = valid_id(provider_item_id)
        if card_id is None:
            return None
        settings = parse_settings(decrypted_credential, None)
        async with guru_client(settings.account, self._transport) as client:
            reader = Reader(client)
            try:
                card = await reader.card(card_id)
            except (GuruNotFoundError, ConnectorPermissionError) as exc:
                raise ConnectorContentError("The Guru card cannot be read any more.") from exc
            # Archived, moved, or unverified since the listing.
            if not wanted(card, settings):
                return None
            folders = await reader.folders(card)
            text = card_text(card, await reader.paths(folders))
            access = await reader.access(card, folders)
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in card_title(card))[:100]
        return Download(text.encode("utf-8"), f"{name}.txt", "text/plain", access)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = parse_settings(decrypted_credential, provider_source_id)
        async with guru_client(settings.account, self._transport) as client:
            reader = Reader(client)
            await reader.require_collections(settings)
            return {
                item.provider_item_id
                for item in items
                if await _is_gone(reader, settings, item.provider_item_id)
            }

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        account = parse_account(decrypted_credential)
        async with guru_client(account, self._transport) as client:
            reader = Reader(client)
            return [
                GroupMembers(group_id=group_id, members=members)
                for group_id in group_ids
                if (members := await reader.members(group_id)) is not None
            ]

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        account = parse_account(decrypted_credential)
        async with guru_client(account, self._transport) as client:
            rows = await client.rows("/collections")
        wanted_text = (query or "").casefold()
        sources = [
            ExternalSource(provider_source_id=found, name=name, source_type="collection")
            for row in rows
            if (found := valid_id(row.get("id")))
            and (name := str(row.get("name") or "").strip() or found)
            and wanted_text in name.casefold()
        ]
        return SourcePage(sources=sources)


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


def _start(before: list[str]) -> Cursor:
    return {"phase": "cards", "token": None, "known": [], "before": before}


def _done(known: list[str]) -> Cursor:
    return {"phase": "done", "known": known}


def _add_ids(known: list[str], ids: Sequence[str]) -> list[str]:
    return sorted({*known, *ids})


async def _walk(
    reader: Reader, scope: Scope, settings: Settings, state: Cursor, page_size: int
) -> tuple[list[NormalizedExternalItem], Cursor]:
    """Card pages until one has a chosen card, the list is over, or the share is used."""
    token: str | None = state["token"]
    cards: list[dict[str, Any]] = []
    for _ in range(MAX_REQUESTS):
        params: dict[str, str | int] = {
            "queryType": "cards",
            "sortField": "dateCreated",
            "sortOrder": "ASC",
            "maxResults": max(1, min(page_size, 50)),
        }
        if token:
            params["token"] = token
        rows, following = await reader.client.page(_SEARCH, params)
        if following is not None and following == token:
            raise ConnectorProviderUnavailableError("The Guru card list does not move on.")
        token = following
        if any(valid_id(row.get("id")) is None for row in rows):
            raise ConnectorProviderUnavailableError("A Guru card has no usable id.")
        cards = [row for row in rows if wanted(row, settings)]
        if cards or token is None:
            break
    items = [await _item(reader, scope, card) for card in cards]
    known = _add_ids(state["known"], [item.provider_item_id for item in items])
    if len(known) > MAX_IDS:
        # Trying again does not help, and a part of the cards would look like removed ones.
        raise ConnectorContentError(
            f"The chosen Guru collections hold more than {MAX_IDS:,} cards. "
            "Choose fewer collections. Nothing was removed."
        )
    return items, {**state, "token": token, "known": known}


async def _item(reader: Reader, scope: Scope, card: dict[str, Any]) -> NormalizedExternalItem:
    folders = await reader.folders(card)
    paths = await reader.paths(folders)
    readable = card
    if card.get("shareStatus") == PRIVATE:
        # Only the single card lists who it is shared with.
        try:
            readable = await reader.card(card["id"])
        except UNREADABLE:
            readable = {**card, "shareStatus": None}
    return card_item(scope, card, paths, await reader.access(readable, folders))


async def _is_gone(reader: Reader, settings: Settings, card_id: str) -> bool:
    """Deleted, archived, not shared with the user any more, or outside of what is chosen."""
    if valid_id(card_id) is None:
        return True
    try:
        card = await reader.card(card_id)
    except (GuruNotFoundError, ConnectorPermissionError):
        return True
    except ConnectorContentError:
        return False  # too large to read, so not known to be gone
    return not wanted(card, settings)
