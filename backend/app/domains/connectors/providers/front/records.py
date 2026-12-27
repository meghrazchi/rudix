"""Reads single records and decides whether they may be synced.

Individual inboxes are private mail and are never read: a conversation is read only when Front
says it is not private and none of its inboxes is individual.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from app.domains.connectors.providers.front.access import article_access, conversation_access
from app.domains.connectors.providers.front.client import FrontClient, FrontNotFoundError, is_id
from app.domains.connectors.providers.front.config import Settings
from app.domains.connectors.providers.front.normalizer import conversation_text, moment
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

LIVE_STATUSES = ("assigned", "unassigned", "archived")
STATUS_PARAMS = tuple(("q[statuses][]", status) for status in LIVE_STATUSES)
MONTH = timedelta(days=30)
MAX_MESSAGE_PAGES = 20


@dataclass(frozen=True)
class Base:
    """A published knowledge base."""

    type: str
    hidden_categories: frozenset[str]
    categories: frozenset[str]

    def access(self, article: Mapping[str, Any], settings: Settings) -> ItemAccess:
        hidden = False
        link = related(article, "category", missing="")
        if link is not None:
            category = str(link).rstrip("/").rsplit("/", 1)[-1]
            # A category that was not listed or not named may be a hidden one.
            hidden = category not in self.categories or category in self.hidden_categories
        return article_access(
            self.type,
            hidden=hidden,
            internal_open=settings.internal_for_teammates,
            external_open=settings.external_for_everyone,
        )


def related(record: Mapping[str, Any], name: str, *, missing: object = None) -> object:
    links = record.get("_links")
    values = links.get("related") if isinstance(links, Mapping) else None
    return values.get(name, missing) if isinstance(values, Mapping) else missing


async def read_base(client: FrontClient, base_id: str) -> Base | None:
    """None when the knowledge base is gone or not published."""
    try:
        data = await client.get(f"/knowledge_bases/{base_id}/content")
    except FrontNotFoundError:
        return None
    status = data.get("status")
    if status == "unpublished":
        return None
    if status != "published":
        raise ConnectorProviderUnavailableError("Front did not say whether a base is published.")
    kind = str(data.get("type"))
    if kind != "external":
        return Base(kind, frozenset(), frozenset())
    rows = await client.every(f"/knowledge_bases/{base_id}/categories", "kbc_")
    parents = {row["id"]: related(row, "parent_category") for row in rows}
    closed = {row["id"] for row in rows if row.get("is_hidden") is not False}

    def hidden(category: str) -> bool:
        seen: set[str] = set()
        while category not in seen:
            seen.add(category)
            if category in closed:
                return True
            parent = parents.get(category)
            if parent is None:
                return False
            category = str(parent).rstrip("/").rsplit("/", 1)[-1]
            if category not in parents:
                return True
        return True

    return Base(kind, frozenset(filter(hidden, parents)), frozenset(parents))


async def read_article(
    client: FrontClient, article_id: str, settings: Settings
) -> tuple[dict[str, Any], ItemAccess] | None:
    """The article with its readers now; None when it may not be synced (any more)."""
    if not settings.knowledge_base:
        return None
    article = await client.get(f"/knowledge_base_articles/{article_id}/content")
    if article.get("status") != "published":
        return None
    base_id = str(related(article, "knowledge_base") or "").rstrip("/").rsplit("/", 1)[-1]
    if not is_id(base_id, "knb_"):
        raise ConnectorProviderUnavailableError("Front did not say where an article belongs.")
    base = await read_base(client, base_id)
    if base is None:
        return None
    return article, base.access(article, settings)


def is_wanted(conversation: Mapping[str, Any], settings: Settings) -> bool:
    """A customer conversation, not private, not deleted, and recent enough."""
    if conversation.get("type") != "conversation" or conversation.get("is_private") is not False:
        return False
    if conversation.get("status") not in LIVE_STATUSES:
        return False
    changed = moment(conversation.get("updated_at")) or moment(conversation.get("created_at"))
    return changed is None or changed >= datetime.now(UTC) - MONTH * settings.history_months


async def shared_inboxes(client: FrontClient, conversation_id: str) -> frozenset[str] | None:
    """The inboxes of a conversation; None when one of them is individual (private mail)."""
    path = f"/conversations/{conversation_id}/inboxes"
    inboxes = await client.every(path, "inb_", limit=None)
    if any(inbox.get("is_private") is not False for inbox in inboxes):
        return None
    return frozenset(row["id"] for row in inboxes)


async def read_conversation(
    client: FrontClient, conversation_id: str, settings: Settings
) -> tuple[dict[str, Any], tuple[str, ...]] | None:
    """The conversation and the chosen shared inboxes it is in; None when it may not be read.
    Its messages are not touched here."""
    if not settings.inboxes:
        return None
    conversation = await client.get(f"/conversations/{conversation_id}")
    if conversation.get("id") != conversation_id or not is_wanted(conversation, settings):
        return None
    inboxes = await shared_inboxes(client, conversation_id)
    chosen = tuple(sorted((inboxes or frozenset()).intersection(settings.inboxes)))
    return (conversation, chosen) if chosen else None


async def read_transcript(
    client: FrontClient, conversation: Mapping[str, Any], settings: Settings
) -> str:
    path = f"/conversations/{conversation['id']}"
    messages: list[dict[str, Any]] = []
    token: str | None = None
    for _ in range(MAX_MESSAGE_PAGES):
        rows, token = await client.page(
            f"{path}/messages",
            "msg_",
            token,
            params=(("sort_by", "created_at"), ("sort_order", "asc")),
        )
        messages.extend(rows)
        if token is None:
            break
    comments = None
    if settings.comments:
        comments = await client.every(f"{path}/comments", "com_", limit=None)
    return conversation_text(conversation, messages, comments, is_complete=token is None)


async def read_access(
    client: FrontClient, kind: str, number: str, settings: Settings
) -> ItemAccess | None:
    """For an item that a listing did not show: None when it is gone or not wanted."""
    try:
        if kind == "article" and is_id(number, "kba_"):
            found = await read_article(client, number, settings)
            return found[1] if found else None
        if kind == "conversation" and is_id(number, "cnv_"):
            read = await read_conversation(client, number, settings)
            return conversation_access(read[1]) if read else None
    except FrontNotFoundError:
        return None
    return None
