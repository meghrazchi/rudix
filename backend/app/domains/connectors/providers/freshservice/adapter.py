"""Freshservice adapter: knowledge base articles and, when switched on, tickets.

Articles have no list of changes: every run walks all of them and compares the ids with the
ids in the cursor, which also finds deleted and unpublished ones. Tickets are listed by update
time; deleted and spam tickets come from their own lists.

A cursor is ``{"phase", "started_at", "known", "tickets", ...}``. ``done`` starts a new delta.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.freshservice import articles
from app.domains.connectors.providers.freshservice.access import Space
from app.domains.connectors.providers.freshservice.client import (
    PAGE_SIZE,
    FreshserviceClient,
    FreshserviceFolderDeniedError,
    FreshserviceNotFoundError,
    FreshserviceTooLargeError,
    freshservice_client,
)
from app.domains.connectors.providers.freshservice.config import (
    Settings,
    parse_account,
    parse_settings,
)
from app.domains.connectors.providers.freshservice.directory import (
    WHOLE_DESK,
    Listing,
    group_members,
    read_space,
    require_admin,
    workspaces,
)
from app.domains.connectors.providers.freshservice.missing import (
    is_there,
    missing_page,
    read_article,
)
from app.domains.connectors.providers.freshservice.normalizer import (
    Scope,
    article_item,
    article_text,
    article_title,
    ticket_item,
    ticket_title,
    timestamp,
)
from app.domains.connectors.providers.freshservice.paging import after_too_large, size_at
from app.domains.connectors.providers.freshservice.tickets import (
    MONTH,
    TICKET_PAGE_SIZE,
    Seen,
    complete,
    iso,
    ticket_page,
    wanted,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.deletions import is_too_much_missing
from app.domains.connectors.sdk.memory import ScopedMemory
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
# Requests of one page while no published article shows up.
MAX_REQUESTS = 10
# The search for changes may lag; repeats have the same hash and cost little.
OVERLAP = timedelta(minutes=15)
# The last phase of a delta that only a full pass can finish.
_FULL = "full_pass"

Cursor = dict[str, Any]


class FreshserviceConnectorAdapter(ConnectorProviderAdapter):
    # Lists are paged by number, so an item can slip past while others are deleted.
    listing_may_omit = True

    def __init__(self, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport
        self._people: Seen = ScopedMemory(ttl_seconds=300)
        self._requesters: ScopedMemory[Listing] = ScopedMemory(max_entries=20, ttl_seconds=300)
        self._trees: ScopedMemory[articles.Tree] = ScopedMemory(max_entries=200, ttl_seconds=300)

    async def discover_sources(
        self,
        *,
        decrypted_credential: dict,
        query: str | None = None,
        cursor: str | None = None,
        page_size: int = 50,
    ) -> SourcePage:
        account = parse_account(decrypted_credential)
        async with freshservice_client(account, self._transport) as client:
            await require_admin(client)
            rows = await workspaces(client)
        sources = [
            ExternalSource(
                provider_source_id=str(row["id"]),
                name=str(row.get("name") or "").strip() or "Workspace",
                source_type="workspace",
            )
            for row in rows
            if row.get("state", "active") == "active"
        ]
        if not rows:
            sources = [ExternalSource(WHOLE_DESK, "Whole service desk", "workspace")]
        wanted_name = (query or "").strip().lower()
        return SourcePage(sources=[s for s in sources if wanted_name in s.name.lower()])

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
        async with freshservice_client(settings.account, self._transport) as client:
            if "phase" not in state:
                space = await _check_account(client, settings)
                state = _first_state(settings, space)
            if state["phase"] == "articles":
                items, state = await _walk(client, scope, settings, state, page_size)
                if not state["walk"]["queue"]:
                    state = _after_articles(state, settings, "done")
            else:
                rows, state, finished = await _ticket_step(client, settings, state, page_size)
                matching = [row for row in rows if wanted(row, settings)]
                completed = await complete(
                    client, settings, matching, self._people, decrypted_credential
                )
                items = [ticket_item(scope, settings, *found) for found in completed]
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
        async with freshservice_client(settings.account, self._transport) as client:
            if state.get("phase", "done") == "done":
                space = await _check_account(client, settings)
                state = _new_cycle(state, settings, space)
            if state["phase"] == "articles":
                items, state = await self._delta_articles(client, scope, settings, state, page_size)
            elif state["phase"] == "missing":
                gone, kept, rest = await missing_page(client, settings, state["missing"])
                items = [DeltaItem(f"article:{value}", is_deleted=True) for value in gone]
                state = {**state, "missing": rest, "known": _add_ids(state["known"], kept)}
                if not rest:
                    state = _after_articles(state, settings, "closing")
            elif state["phase"] == "tickets":
                items, state = await self._delta_tickets(
                    client, scope, settings, state, page_size, decrypted_credential
                )
            else:
                state = await _delta_removed(client, settings, state, page_size)
        if state["phase"] == "closing":
            removals, state = _close(state)
            items += removals
        if state["phase"] == _FULL:
            return DeltaPage(items=items, full_pass_needed=True)
        return DeltaPage(items=items, next_cursor=state, has_more=state["phase"] != "done")

    async def _delta_articles(
        self,
        client: FreshserviceClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[DeltaItem], Cursor]:
        found, state = await _walk(client, scope, settings, state, page_size)
        items = [_upsert(item) for item in found]
        if state["walk"]["queue"]:
            return items, state
        # Only now is the walk complete, so only now can an article count as gone.
        gone = sorted(set(state["before"]) - set(state["known"]))
        if settings.include_articles:
            if is_too_much_missing(len(gone), len(state["before"])):
                return items, {**state, "phase": _FULL}
            if gone:
                return items, {**state, "phase": "missing", "missing": gone}
        return items, _after_articles(state, settings, "closing")

    async def _delta_tickets(
        self,
        client: FreshserviceClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
        credential: dict[str, Any],
    ) -> tuple[list[DeltaItem], Cursor]:
        rows, state, finished = await _ticket_step(client, settings, state, page_size)
        matching = [row for row in rows if wanted(row, settings)]
        completed = await complete(client, settings, matching, self._people, credential)
        items = [_upsert(ticket_item(scope, settings, *found)) for found in completed]
        present = {ticket["id"] for ticket, _, _ in completed}
        state["tickets"] = _add_ids(state["tickets"], present)
        # Reopened, spam, or gone. Removed at the end, when all of them are known.
        left = {row["id"] for row in rows} - present
        state["removed"] = sorted((set(state["removed"]) | left) - present)
        if finished:
            state = {**state, "phase": "deleted", "offset": 0}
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
        async with freshservice_client(settings.account, self._transport) as client:
            try:
                if kind == "article":
                    article = await read_article(client, settings, int(number))
                    if article is None:
                        return None
                    space = await read_space(client, settings.workspace)
                    access = await articles.access_now(
                        client, space, article, self._trees, decrypted_credential
                    )
                    title, text = article_title(article), article_text(article)
                else:
                    ticket = await client.record(f"/api/v2/tickets/{int(number)}", "ticket")
                    if not wanted(ticket, settings):
                        return None
                    completed = await complete(
                        client, settings, [ticket], self._people, decrypted_credential
                    )
                    if not completed:
                        return None
                    title, (_, text, access) = ticket_title(ticket), completed[0]
            except FreshserviceNotFoundError as exc:
                raise ConnectorContentError("The Freshservice item no longer exists.") from exc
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
        folders: dict[int, bool] = {}
        async with freshservice_client(settings.account, self._transport) as client:
            await read_space(client, settings.workspace)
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
                        keep = await is_there(client, settings, int(number), folders)
                    else:
                        ticket = await client.record(f"/api/v2/tickets/{int(number)}", "ticket")
                        keep = wanted(ticket, settings) and (
                            timestamp(ticket.get("updated_at")) >= oldest
                        )
                except (FreshserviceNotFoundError, FreshserviceFolderDeniedError):
                    # A folder closed to the key: who may read it can no longer be told.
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
        account = parse_account(decrypted_credential)
        async with freshservice_client(account, self._transport) as client:
            return await group_members(client, group_ids, self._requesters, decrypted_credential)


def _settings(credential: dict, provider_source_id: str | None) -> Settings:
    settings = parse_settings(credential)
    if provider_source_id and provider_source_id != str(settings.workspace):
        raise ConnectorPermissionError("A Freshservice connection reads one workspace only.")
    return settings


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


async def _check_account(client: FreshserviceClient, settings: Settings) -> Space:
    await require_admin(client)
    return await read_space(client, settings.workspace)


def _upsert(item: NormalizedExternalItem) -> DeltaItem:
    return DeltaItem(item.provider_item_id, item=item)


def _add_ids(known: list[int], ids: Any) -> list[int]:
    merged = sorted({*known, *ids})
    if len(merged) > MAX_IDS:
        raise ConnectorProviderUnavailableError("Freshservice has more items than supported.")
    return merged


def _first_state(settings: Settings, space: Space) -> Cursor:
    now = datetime.now(UTC)
    walk = articles.start()
    if not settings.include_articles:
        walk.queue = []
    return {
        "phase": "articles",
        "started_at": now.isoformat(),
        "since": iso(now - MONTH * settings.history_months),
        "offset": 0,
        "space": asdict(space),
        "walk": asdict(walk),
        "known": [],
        "tickets": [],
    }


def _new_cycle(previous: Cursor, settings: Settings, space: Space) -> Cursor:
    state = _first_state(settings, space)
    if started := previous.get("started_at"):
        state["since"] = iso(timestamp(started) - OVERLAP)
    before = list(previous.get("known", []))
    return {
        **state,
        "before": before,
        "known": [] if settings.include_articles else before,
        "tickets": list(previous.get("tickets", [])),
        "removed": [],
    }


async def _walk(
    client: FreshserviceClient,
    scope: Scope,
    settings: Settings,
    state: Cursor,
    page_size: int,
) -> tuple[list[NormalizedExternalItem], Cursor]:
    """Requests until an article shows up, the walk is over, or the page's share is used."""
    walk = articles.Walk(**state["walk"])
    space = Space(**state["space"])
    found: articles.Found = []
    for _ in range(MAX_REQUESTS):
        if not walk.queue or found:
            break
        found = await articles.step(client, walk, settings.workspace, space, page_size)
    if not walk.queue and walk.refused and not walk.opened:
        raise ConnectorPermissionError("Freshservice denied access to every solution folder.")
    items = [article_item(scope, settings, row, access) for row, access in found]
    known = _add_ids(state["known"], [row["id"] for row, _ in found])
    return items, {**state, "walk": asdict(walk), "known": known}


def _after_articles(state: Cursor, settings: Settings, otherwise: str) -> Cursor:
    if settings.include_tickets:
        return {**state, "phase": "tickets", "offset": 0}
    return _done(state) if otherwise == "done" else {**state, "phase": otherwise}


def _done(state: Cursor) -> Cursor:
    kept = ("started_at", "known", "tickets")
    return {"phase": "done", **{name: state[name] for name in kept}}


async def _ticket_step(
    client: FreshserviceClient,
    settings: Settings,
    state: Cursor,
    page_size: int,
    *,
    only: str | None = None,
) -> tuple[list[dict[str, Any]], Cursor, bool]:
    # Deleted and spam tickets are only counted out: no more requests, so larger pages.
    full = max(1, min(page_size, PAGE_SIZE if only else TICKET_PAGE_SIZE))
    offset = state["offset"]
    size = state.get("size") or size_at(offset, full)
    previous = state.get("last")
    state = {key: value for key, value in state.items() if key not in ("last", "size")}
    try:
        rows, more = await ticket_page(
            client, settings, state["since"], offset, size, only=only, previous=previous
        )
    except FreshserviceTooLargeError as exc:
        # A single ticket that is too large is neither listed nor removed.
        following = after_too_large(offset, size, full, more=exc.more)
        if following is None:
            return [], state, True
        return [], {**state, "offset": following[0], "size": following[1]}, False
    if not more:
        return rows, state, True
    last = [row["id"] for row in rows]
    return rows, {**state, "offset": offset + size, "last": last}, False


async def _delta_removed(
    client: FreshserviceClient, settings: Settings, state: Cursor, page_size: int
) -> Cursor:
    """One page of the deleted or the spam list."""
    phase = state["phase"]
    rows, state, finished = await _ticket_step(client, settings, state, page_size, only=phase)
    # Only rows that say so, in case a list is not filtered as asked.
    marker = "deleted" if phase == "deleted" else "spam"
    ids = {row["id"] for row in rows if row.get(marker) is True}
    state["removed"] = sorted(set(state["removed"]) | ids)
    if finished:
        following = "spam" if phase == "deleted" else "closing"
        state = {**state, "phase": following, "offset": 0}
    return state


def _close(state: Cursor) -> tuple[list[DeltaItem], Cursor]:
    """Report the tickets that left, unless that is suspiciously many."""
    known = set(state["tickets"])
    removed = sorted(known & set(state["removed"]))
    if is_too_much_missing(len(removed), len(known)):
        return [], {**state, "phase": _FULL}
    state = {**state, "tickets": sorted(known - set(removed))}
    items = [DeltaItem(f"ticket:{value}", is_deleted=True) for value in removed]
    return items, _done(state)
