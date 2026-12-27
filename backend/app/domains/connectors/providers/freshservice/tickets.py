"""Ticket lists, conversations, and the two people who can surely open a ticket.

Which other agents see a ticket depends on their roles, whose permissions the API does not
spell out. So the readers are the assigned agent and, while private notes are left out, the
requester. Everybody else is left out.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.freshservice.client import (
    PAGE_SIZE,
    FreshserviceClient,
    FreshserviceNotFoundError,
)
from app.domains.connectors.providers.freshservice.config import Settings
from app.domains.connectors.providers.freshservice.directory import person
from app.domains.connectors.providers.freshservice.normalizer import ticket_text
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

SOLVED = (4, 5)
# Each ticket costs up to three more requests, and a call must fit into one rate limit window.
TICKET_PAGE_SIZE = 10
# 50,000 tickets, as many as a cursor keeps.
MAX_PAGES = 5000
MAX_CONVERSATION_PAGES = 10
MONTH = timedelta(days=30)

# A person who could not be read is remembered as ``False``.
Seen = ScopedMemory[AccessPrincipal | bool]


def iso(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def wanted(ticket: dict[str, Any], settings: Settings) -> bool:
    if ticket.get("spam") is True or ticket.get("deleted") is True:
        return False
    if settings.workspace and ticket.get("workspace_id") not in (None, settings.workspace):
        return False
    return settings.unsolved_tickets or ticket.get("status") in SOLVED


async def ticket_page(
    client: FreshserviceClient,
    settings: Settings,
    since: str,
    page: int,
    page_size: int,
    *,
    only: str | None = None,
    previous: list[int] | None = None,
) -> tuple[list[dict[str, Any]], bool]:
    """Tickets updated since ``since``, and whether another page follows.

    The order is by creation, which an update does not change: a ticket that changes during
    the walk can only show up twice, never move past the walk.
    """
    params: dict[str, str | int] = {"updated_since": since, "order_type": "asc"}
    if settings.workspace:
        params["workspace_id"] = settings.workspace
    if only:
        params["filter"] = only
    # Deleted and spam tickets are only counted out: no more requests, so larger pages.
    size = max(1, min(page_size, PAGE_SIZE if only else TICKET_PAGE_SIZE))
    rows, more = await client.page("/api/v2/tickets", "tickets", page, size, params)
    if more and (page >= MAX_PAGES or (rows and [row["id"] for row in rows] == previous)):
        raise ConnectorProviderUnavailableError("The Freshservice ticket list does not end.")
    return rows, more


async def _conversations(
    client: FreshserviceClient, ticket_id: int
) -> tuple[list[dict[str, Any]], bool]:
    """The oldest ``MAX_CONVERSATION_PAGES`` pages, and whether all of them could be read."""
    found: list[dict[str, Any]] = []
    for page in range(1, MAX_CONVERSATION_PAGES + 1):
        try:
            rows, more = await client.page(
                f"/api/v2/tickets/{ticket_id}/conversations",
                "conversations",
                page,
                PAGE_SIZE,
                {"order_type": "asc"},
            )
        except FreshserviceNotFoundError:
            raise
        except ConnectorContentError:
            return found, False
        found.extend(rows)
        if not more:
            return found, True
    return found, False


async def _agent(client: FreshserviceClient, user_id: int) -> AccessPrincipal | None:
    try:
        user = await client.record(f"/api/v2/agents/{user_id}", "agent")
    except FreshserviceNotFoundError:
        return None
    if user.get("active") is not True or user.get("id") != user_id:
        return None
    return person(user_id, user.get("email"))


async def _requester(client: FreshserviceClient, user_id: int) -> AccessPrincipal | None:
    try:
        user = await client.record(f"/api/v2/requesters/{user_id}", "requester")
    except FreshserviceNotFoundError:
        # Agents raise tickets too, and are not requesters.
        return await _agent(client, user_id)
    if user.get("active") is not True or user.get("id") != user_id:
        return None
    return person(user_id, user.get("primary_email"))


async def ticket_access(
    client: FreshserviceClient,
    settings: Settings,
    ticket: dict[str, Any],
    seen: Seen,
    credential: dict[str, Any],
) -> ItemAccess:
    if "responder_id" not in ticket or "requester_id" not in ticket:
        return ItemAccess.unknown()
    wanted_people = [("agent", ticket["responder_id"])]
    if not settings.private_notes:
        wanted_people.append(("requester", ticket["requester_id"]))
    readers: list[AccessPrincipal] = []
    for role, user_id in wanted_people:
        if type(user_id) is not int:
            continue
        found = seen.get(credential, (role, user_id))
        if found is None:
            read = _agent if role == "agent" else _requester
            found = await read(client, user_id) or False
            seen.put(credential, (role, user_id), found)
        if isinstance(found, AccessPrincipal):
            readers.append(found)
    return ItemAccess.restricted(readers)


async def complete(
    client: FreshserviceClient,
    settings: Settings,
    tickets: Sequence[dict[str, Any]],
    seen: Seen,
    credential: dict[str, Any],
) -> list[tuple[dict[str, Any], str, ItemAccess]]:
    """Each ticket with its text and access. A ticket that no longer exists is left out."""
    found: list[tuple[dict[str, Any], str, ItemAccess]] = []
    for ticket in tickets:
        try:
            entries, is_complete = await _conversations(client, ticket["id"])
        except FreshserviceNotFoundError:
            continue  # deleted since the list; a refusal (403) fails the run instead
        text = ticket_text(ticket, entries, settings, is_complete=is_complete)
        access = await ticket_access(client, settings, ticket, seen, credential)
        found.append((ticket, text, access))
    return found
