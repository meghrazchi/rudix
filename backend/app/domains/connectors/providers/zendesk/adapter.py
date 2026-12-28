"""Zendesk adapter: Help Center articles and tickets.

Zendesk closes its incremental export endpoints to third-party integrations (completion
2027-01-19), so this adapter uses the replacements it names:

- articles: every run lists all of them and compares the ids with the ids in the cursor,
  which also finds archived, deleted, and unpublished articles;
- tickets: search export by update time, which includes archived tickets, plus the list of
  deleted tickets.

A cursor is ``{"phase", "started_at", "known", ...}``. ``done`` starts the next delta.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.zendesk.access import article_access, is_staff
from app.domains.connectors.providers.zendesk.client import (
    ZendeskBadRequestError,
    ZendeskClient,
    ZendeskNotFoundError,
    next_after,
    records,
    zendesk_client,
)
from app.domains.connectors.providers.zendesk.config import (
    Settings,
    parse_settings,
    ticket_matches,
)
from app.domains.connectors.providers.zendesk.directory import Directory
from app.domains.connectors.providers.zendesk.normalizer import (
    Scope,
    article_item,
    article_text,
    article_title,
    ticket_item,
    ticket_title,
    timestamp,
)
from app.domains.connectors.providers.zendesk.tickets import complete_tickets, search_query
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
    ItemPage,
)

ARTICLE_PAGE_SIZE = 100
# Each ticket costs at least one more request, so pages stay small.
TICKET_PAGE_SIZE = 25
MAX_ARTICLES = 50_000
MAX_SEARCH_RESTARTS = 3
# The last phase of a delta that only a full pass can finish.
_MUCH_MISSING = "much_missing"
WINDOW_DAYS = 30
# The search index lags behind changes; repeats have the same hash and cost little.
OVERLAP = timedelta(minutes=15)
# Zendesk lists a deleted ticket for 30 days; an older gap needs a full pass.
DELETED_LIST_DAYS = 29

Cursor = dict[str, Any]


class ZendeskConnectorAdapter(ConnectorProviderAdapter):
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
        settings = parse_settings(decrypted_credential)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        items: list[NormalizedExternalItem] = []
        async with zendesk_client(decrypted_credential, self._transport) as client:
            if "phase" not in state:
                await _require_staff(client)
                state = {"phase": "articles", "started_at": _now().isoformat(), "known": []}
            if state["phase"] == "articles" and not settings.include_articles:
                state = _to_tickets(state)
            if state["phase"] == "articles":
                articles, after = await _article_page(client, state.get("after"), page_size)
                items = [article_item(scope, settings, a, article_access(a)) for a in articles]
                state["known"] = _add_ids(state["known"], articles)
                state = {**state, "after": after} if after else _to_tickets(state)
            elif state["phase"] == "tickets" and settings.include_tickets:
                items, state = await self._full_tickets(client, scope, settings, state, page_size)
            else:
                state = {**state, "phase": "done"}
        return ItemPage(items=items, next_cursor=state, has_more=True)

    async def _full_tickets(
        self,
        client: ZendeskClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[NormalizedExternalItem], Cursor]:
        """One search page of one 30-day window; the last window has no upper bound."""
        window = int(state.get("window", 0))
        months = settings.history_months
        start = timestamp(state["started_at"]) - timedelta(days=WINDOW_DAYS * months)
        lower = start + timedelta(days=WINDOW_DAYS * window)
        upper = None if window >= months - 1 else lower + timedelta(days=WINDOW_DAYS)
        query = search_query(
            settings, after=lower - timedelta(seconds=1), before=upper, filtered=True
        )
        tickets, state, finished = await _search_page(client, query, state, page_size)
        matching = [t for t in tickets if ticket_matches(t, settings)]
        items = [
            ticket_item(scope, settings, ticket, text, access)
            for ticket, text, access in await complete_tickets(client, settings, matching)
        ]
        if finished:
            state = {**state, "phase": "done"} if upper is None else {**state, "window": window + 1}
        return items, state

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
        settings = parse_settings(decrypted_credential)
        scope = _scope(organization_id, connection_id, external_source_id)
        state: Cursor = dict(cursor)
        items: list[DeltaItem] = []
        gap = False
        async with zendesk_client(decrypted_credential, self._transport) as client:
            if state.get("phase", "done") == "done":
                await _require_staff(client)
                state = _new_cycle(state, settings)
            if state["phase"] == "articles":
                items, state = await self._delta_articles(client, scope, settings, state, page_size)
            elif state["phase"] == "tickets":
                items, state = await self._delta_tickets(client, scope, settings, state, page_size)
            else:
                gap = _missed_deletions(state)
                items, state = await _delta_deleted(client, state)
        if state["phase"] == _MUCH_MISSING:
            return DeltaPage(items=items, full_pass_needed=True)
        finished = state["phase"] == "done"
        return DeltaPage(
            items=items,
            next_cursor=state,
            has_more=not finished,
            full_pass_needed=finished and gap,
        )

    async def _delta_articles(
        self,
        client: ZendeskClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[DeltaItem], Cursor]:
        articles: list[dict[str, Any]] = []
        after = None
        if settings.include_articles:
            articles, after = await _article_page(client, state.get("after"), page_size)
        items = [_upsert(article_item(scope, settings, a, article_access(a))) for a in articles]
        state["seen"] = _add_ids(state["seen"], articles)
        if after:
            return items, {**state, "after": after}
        # Only now is the listing complete, so only now can an article count as gone.
        gone = sorted(set(state["known"]) - set(state["seen"]))
        if is_too_much_missing(len(gone), len(state["known"])):
            return items, {**state, "phase": _MUCH_MISSING}
        items += [DeltaItem(f"article:{value}", is_deleted=True) for value in gone]
        phase = "tickets" if settings.include_tickets else "done"
        return items, {
            "phase": phase,
            "started_at": state["started_at"],
            "since": state["since"],
            "known": state["seen"],
        }

    async def _delta_tickets(
        self,
        client: ZendeskClient,
        scope: Scope,
        settings: Settings,
        state: Cursor,
        page_size: int,
    ) -> tuple[list[DeltaItem], Cursor]:
        since = timestamp(state["since"])
        query = search_query(settings, after=since, before=None, filtered=False)
        tickets, state, finished = await _search_page(client, query, state, page_size)
        matching = [t for t in tickets if ticket_matches(t, settings)]
        completed = await complete_tickets(client, settings, matching)
        items = [
            _upsert(ticket_item(scope, settings, ticket, text, access))
            for ticket, text, access in completed
        ]
        # Reopened, moved out of the selection, or gone.
        present = {int(ticket["id"]) for ticket, _, _ in completed}
        items += [
            DeltaItem(f"ticket:{int(t['id'])}", is_deleted=True)
            for t in tickets
            if int(t["id"]) not in present
        ]
        return items, {**state, "phase": "deleted"} if finished else state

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
        async with zendesk_client(decrypted_credential, self._transport) as client:
            try:
                if kind == "article":
                    data = await client.get(f"/api/v2/help_center/articles/{int(number)}")
                    article = data.get("article")
                    if not isinstance(article, dict) or article.get("draft") is not False:
                        return None
                    title, text = article_title(article), article_text(article)
                else:
                    data = await client.get(f"/api/v2/tickets/{int(number)}")
                    ticket = data.get("ticket")
                    if not isinstance(ticket, dict) or not ticket_matches(ticket, settings):
                        return None
                    completed = await complete_tickets(client, settings, [ticket])
                    if not completed:
                        return None
                    title, text = ticket_title(ticket), completed[0][1]
            except ZendeskNotFoundError as exc:
                raise ConnectorContentError("Zendesk item no longer exists") from exc
        name = "".join(c if c.isalnum() or c in " -_" else "_" for c in title)[:100]
        return text.encode("utf-8"), f"{name}.txt", "text/plain"

    async def read_own_account(self, *, decrypted_credential: dict, sign_in: dict) -> str | None:
        async with zendesk_client(decrypted_credential, self._transport) as client:
            user = (await client.get("/api/v2/users/me")).get("user")
        # Only the team of the customer is listed as readers. Visitors have an id too.
        return str(user["id"]) if isinstance(user, dict) and is_staff(user) else None

    async def fetch_group_members(
        self,
        *,
        group_ids: Sequence[str],
        decrypted_credential: dict,
    ) -> list[GroupMembers]:
        if not group_ids:
            return []
        async with zendesk_client(decrypted_credential, self._transport) as client:
            directory = Directory(client)
            try:
                await directory.load_staff()
            except ConnectorPermissionError:
                return []
            return await directory.members(group_ids)


def _now() -> datetime:
    return datetime.now(UTC)


def _scope(organization_id: str, connection_id: str, external_source_id: str | None) -> Scope:
    return Scope(
        UUID(organization_id),
        UUID(connection_id),
        UUID(external_source_id) if external_source_id else None,
    )


def _upsert(item: NormalizedExternalItem) -> DeltaItem:
    return DeltaItem(item.provider_item_id, item=item)


def _to_tickets(state: Cursor) -> Cursor:
    return {"phase": "tickets", "started_at": state["started_at"], "known": state["known"]}


def _missed_deletions(state: Cursor) -> bool:
    age = timestamp(state["started_at"]) - timestamp(state["since"])
    return age > timedelta(days=DELETED_LIST_DAYS)


def _new_cycle(previous: Cursor, settings: Settings) -> Cursor:
    now = _now()
    if started := previous.get("started_at"):
        since = timestamp(started) - OVERLAP
    else:
        since = now - timedelta(days=WINDOW_DAYS * settings.history_months)
    return {
        "phase": "articles",
        "started_at": now.isoformat(),
        "since": since.isoformat(),
        "known": list(previous.get("known", [])),
        "seen": [],
    }


async def _require_staff(client: ZendeskClient) -> None:
    """An end user's token would read a different, partial help desk."""
    user = (await client.get("/api/v2/users/me")).get("user")
    if not isinstance(user, dict) or user.get("role") not in ("agent", "admin"):
        raise ConnectorPermissionError("Zendesk connection needs an agent or admin account")


async def _article_page(
    client: ZendeskClient, after: str | None, page_size: int
) -> tuple[list[dict[str, Any]], str | None]:
    """Published articles of one page, and the cursor of the next."""
    params: dict[str, str | int] = {"page[size]": max(1, min(page_size, ARTICLE_PAGE_SIZE))}
    if after:
        params["page[after]"] = after
    data = await client.get("/api/v2/help_center/articles", params)
    articles = [a for a in records(data, "articles") if a.get("draft") is False]
    return articles, next_after(data, after)


def _add_ids(known: list[int], articles: list[dict[str, Any]]) -> list[int]:
    ids = sorted({*known, *(int(article["id"]) for article in articles)})
    if len(ids) > MAX_ARTICLES:
        raise ConnectorProviderUnavailableError("Zendesk has more articles than supported")
    return ids


async def _search_page(
    client: ZendeskClient, query: str, state: Cursor, page_size: int
) -> tuple[list[dict[str, Any]], Cursor, bool]:
    """One page of the ticket search, the updated cursor, and whether the query is done.

    A search cursor expires after an hour. A rejected one restarts the same query.
    """
    after = state.get("after")
    params: dict[str, str | int] = {
        "query": query,
        "filter[type]": "ticket",
        "page[size]": max(1, min(page_size, TICKET_PAGE_SIZE)),
    }
    if after:
        params["page[after]"] = after
    rest = {k: v for k, v in state.items() if k not in ("after", "restarts")}
    restarts = int(state.get("restarts", 0))
    try:
        data = await client.get("/api/v2/search/export", params)
    except ZendeskBadRequestError:
        if not after or restarts >= MAX_SEARCH_RESTARTS:
            raise
        return [], {**rest, "restarts": restarts + 1}, False
    following = next_after(data, after)
    if following is None:
        return records(data, "results"), rest, True
    if restarts:
        rest["restarts"] = restarts
    return records(data, "results"), {**rest, "after": following}, False


async def _delta_deleted(client: ZendeskClient, state: Cursor) -> tuple[list[DeltaItem], Cursor]:
    """Every ticket Zendesk still lists as deleted; removing one twice does nothing."""
    params: dict[str, str | int] = {"page[size]": 100}
    if after := state.get("after"):
        params["page[after]"] = after
    data = await client.get("/api/v2/deleted_tickets", params)
    items = [
        DeltaItem(f"ticket:{int(row['id'])}", is_deleted=True)
        for row in records(data, "deleted_tickets")
    ]
    following = next_after(data, after)
    if following:
        return items, {**state, "after": following}
    return items, {"phase": "done", "started_at": state["started_at"], "known": state["known"]}
