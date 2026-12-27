"""Ticket search and the calls that complete a ticket: comments, people, field names."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.providers.zendesk.access import is_staff, person, ticket_access
from app.domains.connectors.providers.zendesk.client import (
    ZendeskClient,
    ZendeskNotFoundError,
    records,
)
from app.domains.connectors.providers.zendesk.config import SOLVED, Settings
from app.domains.connectors.providers.zendesk.normalizer import ticket_text
from app.domains.connectors.schemas.access import ItemAccess

MAX_COMMENT_PAGES = 10


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def search_query(
    settings: Settings, *, after: datetime, before: datetime | None, filtered: bool
) -> str:
    """Tickets updated in a time span. Repeated properties are alternatives in Zendesk."""
    terms = [f"updated>{_iso(after)}"]
    if before is not None:
        terms.append(f"updated<{_iso(before)}")
    if filtered:
        if not settings.all_statuses:
            terms += [f"status:{status}" for status in SOLVED]
        terms += [f"group:{group_id}" for group_id in settings.group_ids]
        terms += [f"brand:{brand_id}" for brand_id in settings.brand_ids]
    return " ".join(terms)


async def _comments(client: ZendeskClient, ticket_id: int) -> list[dict[str, Any]]:
    """The first ``MAX_COMMENT_PAGES`` pages, oldest first."""
    comments: list[dict[str, Any]] = []
    pages = 0
    async for data in client.pages(f"/api/v2/tickets/{ticket_id}/comments"):
        comments.extend(records(data, "comments"))
        pages += 1
        if pages == MAX_COMMENT_PAGES:
            break
    return comments


async def field_names(client: ZendeskClient, settings: Settings) -> dict[str, str]:
    if not settings.custom_field_ids:
        return {}
    names: dict[str, str] = {}
    async for data in client.pages("/api/v2/ticket_fields"):
        for field in records(data, "ticket_fields"):
            names[str(field.get("id"))] = str(field.get("title") or field.get("id"))
    return names


async def complete_tickets(
    client: ZendeskClient, settings: Settings, tickets: Sequence[dict[str, Any]]
) -> list[tuple[dict[str, Any], str, ItemAccess]]:
    """Each ticket with its text and access. A ticket that no longer exists is left out."""
    found: list[tuple[dict[str, Any], list[dict[str, Any]]]] = []
    for ticket in tickets:
        try:
            found.append((ticket, await _comments(client, int(ticket["id"]))))
        except ZendeskNotFoundError:
            continue  # deleted since the search; a refusal (403) fails the run instead
    wanted = {c.get("author_id") for _, comments in found for c in comments}
    wanted |= {ticket.get("assignee_id") for ticket, _ in found}
    ids = sorted(value for value in wanted if isinstance(value, int) and value > 0)
    users: dict[object, dict[str, Any]] = {}
    identities: list[dict[str, Any]] = []
    for start in range(0, len(ids), 100):
        batch = ",".join(str(value) for value in ids[start : start + 100])
        data = await client.get("/api/v2/users/show_many", {"ids": batch, "include": "identities"})
        users.update({user.get("id"): user for user in records(data, "users")})
        identities.extend(e for e in data.get("identities") or [] if isinstance(e, dict))
    names = {key: str(user["name"]) for key, user in users.items() if user.get("name")}
    custom = await field_names(client, settings) if found else {}
    result: list[tuple[dict[str, Any], str, ItemAccess]] = []
    for ticket, comments in found:
        assignee = users.get(ticket.get("assignee_id"))
        reader = person(assignee, identities) if assignee and is_staff(assignee) else None
        text = ticket_text(ticket, comments, names, settings, custom)
        result.append((ticket, text, ticket_access(ticket, reader)))
    return result
