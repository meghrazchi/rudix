"""Ticket lists, conversations, and which tickets belong to the selection."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.freshdesk.access import ticket_access
from app.domains.connectors.providers.freshdesk.client import (
    PAGE_SIZE,
    FreshdeskClient,
    FreshdeskNotFoundError,
)
from app.domains.connectors.providers.freshdesk.config import Settings
from app.domains.connectors.providers.freshdesk.directory import responders
from app.domains.connectors.providers.freshdesk.normalizer import ticket_text, timestamp
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

SOLVED = (4, 5)
# Each ticket costs at least one more request, so pages stay small.
TICKET_PAGE_SIZE = 25
MAX_CONVERSATION_PAGES = 10
MAX_PAGES_PER_SECOND = 300
MONTH = timedelta(days=30)


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def wanted(ticket: dict[str, Any], settings: Settings) -> bool:
    if ticket.get("spam") is True or ticket.get("deleted") is True:
        return False
    return settings.unsolved_tickets or ticket.get("status") in SOLVED


async def ticket_page(
    client: FreshdeskClient,
    since: str,
    page: int,
    page_size: int,
    *,
    only: str | None = None,
    previous: list[int] | None = None,
) -> tuple[list[dict[str, Any]], tuple[str, int] | None]:
    """Tickets updated since ``since``, oldest first, and where to go on.

    Freshdesk gives at most 300 pages, and a ticket that changes moves to the end, which would
    shift others over a page boundary. So the next request starts at the last time seen
    instead of counting on; only tickets of one and the same second are paged by number.
    """
    params: dict[str, str | int] = {
        "updated_since": since,
        "order_by": "updated_at",
        "order_type": "asc",
        "include": "description",
    }
    if only:
        params["filter"] = only
    size = max(1, min(page_size, TICKET_PAGE_SIZE))
    rows, more = await client.page("/api/v2/tickets", page, size, params)
    if not more:
        return rows, None
    # Page 1 of a later time may repeat the page before; a later page number never does.
    if page > 1 and [row["id"] for row in rows] == previous:
        raise ConnectorProviderUnavailableError("Freshdesk repeats a page of tickets.")
    if not rows:
        return rows, (since, _next_number(page))
    # One second earlier: whether the filter includes its own time is not documented.
    last = timestamp(rows[-1].get("updated_at")) - timedelta(seconds=1)
    if last > timestamp(since):
        return rows, (iso(last), 1)
    return rows, (since, _next_number(page))


def _next_number(page: int) -> int:
    if page >= MAX_PAGES_PER_SECOND:
        raise ConnectorProviderUnavailableError("Too many Freshdesk tickets changed at once.")
    return page + 1


async def _conversations(
    client: FreshdeskClient, ticket_id: int
) -> tuple[list[dict[str, Any]], bool]:
    """The oldest ``MAX_CONVERSATION_PAGES`` pages, up to one that is too large to read, and
    whether there was no such page."""
    found: list[dict[str, Any]] = []
    for page in range(1, MAX_CONVERSATION_PAGES + 1):
        try:
            rows, more = await client.page(
                f"/api/v2/tickets/{ticket_id}/conversations", page, PAGE_SIZE
            )
        except FreshdeskNotFoundError:
            raise
        except ConnectorContentError:
            return found, False
        found.extend(rows)
        if not more:
            break
    return found, True


async def complete(
    client: FreshdeskClient, settings: Settings, tickets: Sequence[dict[str, Any]]
) -> list[tuple[dict[str, Any], str, ItemAccess]]:
    """Each ticket with its text and access. A ticket that no longer exists is left out."""
    found: list[tuple[dict[str, Any], str]] = []
    for ticket in tickets:
        try:
            entries, is_complete = await _conversations(client, ticket["id"])
        except FreshdeskNotFoundError:
            continue  # deleted since the list; a refusal (403) fails the run instead
        text = ticket_text(ticket, entries, settings, is_complete=is_complete)
        found.append((ticket, text))
    agents = await responders(client, (ticket.get("responder_id") for ticket, _ in found))
    return [
        (ticket, text, ticket_access(ticket, agents.get(ticket.get("responder_id"))))
        for ticket, text in found
    ]
