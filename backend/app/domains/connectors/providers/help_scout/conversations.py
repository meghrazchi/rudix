"""Conversations of shared inboxes (Inbox API v3)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app.domains.connectors.providers.help_scout.client import INBOX_HOST, HelpScoutClient
from app.domains.connectors.providers.help_scout.config import Settings
from app.domains.connectors.providers.help_scout.normalizer import conversation_text, moment
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorProviderUnavailableError,
)

LIST_PATH = "/v3/conversations"
LIVE_STATUSES = ("active", "closed", "pending")
MONTH = timedelta(days=30)
MAX_THREAD_PAGES = 20


def history_start(settings: Settings) -> str:
    start = datetime.now(UTC) - MONTH * settings.history_months
    return start.strftime("%Y-%m-%dT%H:%M:%SZ")


def is_wanted(row: Mapping[str, Any]) -> bool:
    """Sent, not deleted, and not spam."""
    return row.get("state") == "published" and row.get("status") in LIVE_STATUSES


def _next_cursor(data: Mapping[str, Any], current: str | None) -> str | None:
    links = data.get("_links")
    if not isinstance(links, Mapping):
        raise ConnectorProviderUnavailableError("The Help Scout answer is not a list.")
    link = links.get("next")
    if link is None:
        return None
    try:
        parts = urlsplit(str(link.get("href") if isinstance(link, Mapping) else link))
    except ValueError:
        parts = urlsplit("")
    cursor = parse_qs(parts.query).get("cursor", [""])[0]
    if (
        parts.scheme != "https"
        or parts.netloc != INBOX_HOST
        or parts.path != LIST_PATH
        or not cursor
        or cursor == current
    ):
        # Taken for the end, the rest of the list would look removed.
        raise ConnectorProviderUnavailableError("Help Scout sent a next link that is not usable.")
    return cursor


async def conversation_page(
    client: HelpScoutClient, inbox_id: int, since: str, cursor: str | None
) -> tuple[list[dict[str, Any]], str | None]:
    params: dict[str, str | int] = {
        "inboxId": inbox_id,
        "status": ",".join(LIVE_STATUSES),
        "modifiedSince": since,
        # Creation order does not move while the list is read.
        "sortField": "createdAt",
        "sortOrder": "asc",
    }
    if cursor:
        params["cursor"] = cursor
    data = await client.inbox(LIST_PATH, params)
    following = _next_cursor(data, cursor)
    embedded = data.get("_embedded", {})
    rows = embedded.get("conversations", []) if isinstance(embedded, Mapping) else None
    if not isinstance(rows, list) or not all(
        isinstance(row, dict) and type(row.get("id")) is int for row in rows
    ):
        raise ConnectorProviderUnavailableError("The Help Scout answer is not a list.")
    return rows, following


async def read_conversation(
    client: HelpScoutClient, number: int, settings: Settings
) -> tuple[dict[str, Any], int] | None:
    """The conversation and its inbox; None when it may not be synced."""
    row = await client.inbox(f"{LIST_PATH}/{number}")
    inbox_id = row.get("mailboxId")
    if row.get("id") != number or type(inbox_id) is not int:
        raise ConnectorContentError("The Help Scout answer is not the conversation.")
    if inbox_id not in settings.inboxes or not is_wanted(row):
        return None
    return row, inbox_id


def is_too_old(row: Mapping[str, Any], since: str) -> bool:
    """For a conversation the list did not show: every time it names is before the history."""
    waiting = row.get("customerWaitingSince")
    values = [row.get(name) for name in ("createdAt", "userUpdatedAt", "closedAt")]
    values.append(waiting.get("time") if isinstance(waiting, Mapping) else None)
    times = [when for value in values if (when := moment(value))]
    start = moment(since)
    return bool(times) and start is not None and max(times) < start


async def read_transcript(
    client: HelpScoutClient, row: Mapping[str, Any], settings: Settings
) -> str:
    path = f"{LIST_PATH}/{row['id']}/threads"
    threads: list[dict[str, Any]] = []
    total = 1
    number = 1
    # Newest first, so a very long conversation loses its oldest part.
    while number <= min(total, MAX_THREAD_PAGES):
        data = await client.inbox(path, {"page": number} if number > 1 else None)
        embedded = data.get("_embedded", {})
        rows = embedded.get("threads", []) if isinstance(embedded, Mapping) else None
        page = data.get("page")
        found = page.get("totalPages") if isinstance(page, Mapping) else None
        if not isinstance(rows, list) or type(found) is not int:
            raise ConnectorProviderUnavailableError("The Help Scout answer is not a list.")
        threads.extend(thread for thread in rows if isinstance(thread, dict))
        total = found
        number += 1
    return conversation_text(row, threads, notes=settings.notes, is_complete=total < number)
