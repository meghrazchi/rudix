"""Freshdesk adapter: knowledge base articles and, when switched on, tickets.

Articles have no list of changes: every run walks all of them and compares the ids with the
ids in the cursor, which also finds deleted and unpublished ones. Tickets are listed by update
time; deleted and spam tickets come from their own lists.

A cursor is ``{"phase", "started_at", "known", "tickets", ...}``. ``done`` starts a new delta.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.freshdesk import articles
from app.domains.connectors.providers.freshdesk.client import (
    FreshdeskClient,
    FreshdeskNotFoundError,
    freshdesk_client,
)
from app.domains.connectors.providers.freshdesk.config import (
    Settings,
    parse_account,
    parse_settings,
)
from app.domains.connectors.providers.freshdesk.directory import group_members, require_admin
from app.domains.connectors.providers.freshdesk.normalizer import (
    Scope,
    article_item,
    article_text,
    article_title,
    ticket_item,
    ticket_title,
    timestamp,
)
from app.domains.connectors.providers.freshdesk.tickets import (
    MONTH,
    complete,
    iso,
    ticket_page,
    wanted,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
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
)

MAX_IDS = 50_000
# Requests of one page while only empty folders and drafts are found.
MAX_REQUESTS = 10
# The search for changes may lag; repeats have the same hash and cost little.
OVERLAP = timedelta(minutes=15)
# Freshdesk keeps a deleted ticket for 30 days; an older gap needs a full pass.
DELETED_LIST_DAYS = 29
# The last phase of a delta that only a full pass can finish.
_FULL = "full_pass"

Cursor = dict[str, Any]


class FreshdeskConnectorAdapter(ConnectorProviderAdapter):
    # Lists are paged by number, so an item can slip past while others are deleted.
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
        settings = _settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        items: list[NormalizedExternalItem] = []
        async with freshdesk_client(settings.account, self._transport) as client:
            if "phase" not in state:
                await require_admin(client, settings)
                state = _first_state(settings)
            if state["phase"] == "articles":
                items, state = await _walk(client, scope, settings, state, page_size)
                if not state["queue"]:
                    state = _after_articles(state, settings, "done")
            else:
                rows, state, finished = await _ticket_step(client, state, page_size)
                matching = [row for row in rows if wanted(row, settings)]
                items = [
                    ticket_item(scope, settings, ticket, text, access)
                    for ticket, text, access in await complete(client, settings, matching)
                ]
                state["tickets"] = _add_ids(state["tickets"], [row["id"] for row in matching])
                if finished:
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
        settings = _settings(decrypted_credential, provider_source_id)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        items: list[DeltaItem] = []
        async with freshdesk_client(settings.account, self._transport) as client:
            if state.get("phase", "done") == "done":
                await require_admin(client, settings)
                state = _new_cycle(state, settings)
            if state["phase"] == "articles":
                items, state = await self._delta_articles(client, scope, settings, state, page_size)
            elif state["phase"] == "tickets":
                items, state = await self._delta_tickets(client, scope, settings, state, page_size)
            else:
                state = await _delta_removed(client, state, page_size)
        if state["phase"] == "closing":
            removals, state = _close(state)
            items += removals
        if state["phase"] == _FULL:
            return DeltaPage(items=items, full_pass_needed=True)
        finished = state["phase"] == "done"
        return DeltaPage(
            items=items,
            next_cursor=state,
            has_more=not finished,
            full_pass_needed=finished and state.pop("gap", False),
        )

    async def _delta_articles(
        self,
        client: FreshdeskClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[DeltaItem], Cursor]:
        found, state = await _walk(client, scope, settings, state, page_size)
        items = [_upsert(item) for item in found]
        if state["queue"]:
            return items, state
        # Only now is the walk complete, so only now can an article count as gone.
        gone = sorted(set(state["before"]) - set(state["known"]))
        if settings.include_articles:
            if is_too_much_missing(len(gone), len(state["before"])):
                return items, {**state, "phase": _FULL}
            items += [DeltaItem(f"article:{value}", is_deleted=True) for value in gone]
        return items, _after_articles(state, settings, "closing")

    async def _delta_tickets(
        self,
        client: FreshdeskClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[DeltaItem], Cursor]:
        rows, state, finished = await _ticket_step(client, state, page_size)
        matching = [row for row in rows if wanted(row, settings)]
        completed = await complete(client, settings, matching)
        items = [
            _upsert(ticket_item(scope, settings, ticket, text, access))
            for ticket, text, access in completed
        ]
        present = {ticket["id"] for ticket, _, _ in completed}
        state["tickets"] = _add_ids(state["tickets"], present)
        # Reopened, spam, or gone. Removed at the end, when all of them are known.
        left = {row["id"] for row in rows} - present
        state["removed"] = sorted((set(state["removed"]) | left) - present)
        if finished:
            state = {**state, "phase": "deleted", "since": state["first_since"], "page": 1}
        return items, state

    async def download_file_content(
        self,
        *,
        provider_item_id: str,
        mime_type: str | None,
        decrypted_credential: dict,
    ) -> tuple[bytes, str, str] | None:
        kind, _, number = provider_item_id.partition(":")
        if kind not in ("article", "ticket") or not number.isdecimal():
            return None
        settings = parse_settings(decrypted_credential)
        # Switched off since the listing.
        if not (settings.include_articles if kind == "article" else settings.include_tickets):
            return None
        async with freshdesk_client(settings.account, self._transport) as client:
            try:
                if kind == "article":
                    read = await articles.read_article(client, int(number))
                    if read is None:
                        return None
                    article, access = read
                    title, text = article_title(article), article_text(article)
                else:
                    ticket = await client.record(f"/api/v2/tickets/{int(number)}")
                    if not wanted(ticket, settings):
                        return None
                    completed = await complete(client, settings, [ticket])
                    if not completed:
                        return None
                    title, (_, text, access) = ticket_title(ticket), completed[0]
            except FreshdeskNotFoundError as exc:
                raise ConnectorContentError("The Freshdesk item no longer exists.") from exc
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
        return Download(text.encode("utf-8"), f"{name}.txt", "text/plain", access)

    async def find_gone(
        self,
        *,
        items: Sequence[MissingItem],
        provider_source_id: str | None,
        decrypted_credential: dict,
    ) -> set[str]:
        settings = _settings(decrypted_credential, provider_source_id)
        oldest = datetime.now(UTC) - MONTH * settings.history_months
        gone: set[str] = set()
        async with freshdesk_client(settings.account, self._transport) as client:
            for item in items:
                kind, _, number = item.provider_item_id.partition(":")
                chosen = {
                    "article": settings.include_articles,
                    "ticket": settings.include_tickets,
                }.get(kind, False)
                if not chosen or not number.isdecimal():
                    gone.add(item.provider_item_id)
                    continue
                try:
                    if kind == "article":
                        keep = await articles.read_article(client, int(number)) is not None
                    else:
                        ticket = await client.record(f"/api/v2/tickets/{int(number)}")
                        keep = wanted(ticket, settings) and (
                            timestamp(ticket.get("updated_at")) >= oldest
                        )
                except FreshdeskNotFoundError:
                    keep = False
                except (ConnectorPermissionError, ConnectorContentError):
                    continue  # refused or too large to read, so not known to be gone
                if not keep:
                    gone.add(item.provider_item_id)
        return gone

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        async with freshdesk_client(parse_account(decrypted_credential), self._transport) as client:
            return await group_members(client, group_ids)


def _settings(credential: dict, provider_source_id: str | None) -> Settings:
    if provider_source_id:
        # Going on would sync the whole help desk for a part of it.
        raise ConnectorPermissionError("Freshdesk connections have no separate sources.")
    return parse_settings(credential)


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


def _upsert(item: NormalizedExternalItem) -> DeltaItem:
    return DeltaItem(item.provider_item_id, item=item)


def _add_ids(known: list[int], ids: Any) -> list[int]:
    merged = sorted({*known, *ids})
    if len(merged) > MAX_IDS:
        raise ConnectorProviderUnavailableError("Freshdesk has more items than supported.")
    return merged


def _history_start(now: datetime, settings: Settings) -> str:
    return iso(now - MONTH * settings.history_months)


def _first_state(settings: Settings) -> Cursor:
    now = datetime.now(UTC)
    return {
        "phase": "articles",
        "started_at": now.isoformat(),
        "since": _history_start(now, settings),
        "page": 1,
        "queue": articles.start() if settings.include_articles else [],
        "folders": 0,
        "known": [],
        "tickets": [],
    }


def _new_cycle(previous: Cursor, settings: Settings) -> Cursor:
    state = _first_state(settings)
    if started := previous.get("started_at"):
        last = timestamp(started)
        state["since"] = iso(last - OVERLAP)
        state["gap"] = datetime.now(UTC) - last > timedelta(days=DELETED_LIST_DAYS)
    before = list(previous.get("known", []))
    return {
        **state,
        "first_since": state["since"],
        "before": before,
        "known": [] if settings.include_articles else before,
        "tickets": list(previous.get("tickets", [])),
        "removed": [],
    }


async def _walk(
    client: FreshdeskClient,
    scope: Scope,
    settings: Settings,
    state: Cursor,
    page_size: int,
) -> tuple[list[NormalizedExternalItem], Cursor]:
    """Requests until an article shows up, the walk is over, or the page's share is used."""
    queue, folders = state["queue"], state["folders"]
    found: articles.Found = []
    for _ in range(MAX_REQUESTS):
        if not queue or found:
            break
        found, queue, folders = await articles.step(client, queue, folders, page_size)
    items = [article_item(scope, settings, row, access) for row, access in found]
    known = _add_ids(state["known"], [row["id"] for row, _ in found])
    return items, {**state, "queue": queue, "folders": folders, "known": known}


def _after_articles(state: Cursor, settings: Settings, otherwise: str) -> Cursor:
    if settings.include_tickets:
        return {**state, "phase": "tickets"}
    return _done(state) if otherwise == "done" else {**state, "phase": otherwise}


def _done(state: Cursor) -> Cursor:
    kept = ("started_at", "known", "tickets")
    return {"phase": "done", **{name: state[name] for name in kept}}


async def _ticket_step(
    client: FreshdeskClient, state: Cursor, page_size: int, *, only: str | None = None
) -> tuple[list[dict[str, Any]], Cursor, bool]:
    rows, following = await ticket_page(
        client, state["since"], state["page"], page_size, only=only, previous=state.get("last")
    )
    state = {key: value for key, value in state.items() if key != "last"}
    if following is None:
        return rows, state, True
    last = [row["id"] for row in rows]
    return rows, {**state, "since": following[0], "page": following[1], "last": last}, False


async def _delta_removed(client: FreshdeskClient, state: Cursor, page_size: int) -> Cursor:
    """One page of the deleted or the spam list."""
    phase = state["phase"]
    rows, state, finished = await _ticket_step(client, state, page_size, only=phase)
    # Only rows that say so, in case a list is not filtered as asked.
    marker = "deleted" if phase == "deleted" else "spam"
    ids = {row["id"] for row in rows if row.get(marker) is True}
    state["removed"] = sorted(set(state["removed"]) | ids)
    if finished:
        following = "spam" if phase == "deleted" else "closing"
        state = {**state, "phase": following, "since": state["first_since"], "page": 1}
    return state


def _close(state: Cursor) -> tuple[list[DeltaItem], Cursor]:
    """Report the tickets that left, unless that is suspiciously many."""
    known = set(state["tickets"])
    removed = sorted(known & set(state["removed"]))
    if is_too_much_missing(len(removed), len(known)):
        return [], {**state, "phase": _FULL}
    state = {**state, "tickets": sorted(known - set(removed))}
    items = [DeltaItem(f"ticket:{value}", is_deleted=True) for value in removed]
    return items, {**_done(state), "gap": state.get("gap", False)}
