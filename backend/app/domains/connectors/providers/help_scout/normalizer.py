"""Help Scout JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.providers.help_scout.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

ARTICLE = "article"
CONVERSATION = "conversation"
MAX_TEXT_CHARS = 1_000_000
_MAX_HTML_CHARS = 3 * MAX_TEXT_CHARS
MORE_NOTE = "\n[Only the newest part of this conversation was read.]\n"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_APP = "https://secure.helpscout.net/"
_BLOCKS = frozenset(
    "address article blockquote br div dl dt dd figure h1 h2 h3 h4 h5 h6 hr li ol p pre "
    "section table tr ul".split()
)
_THREAD_TYPES = frozenset(
    {"beaconchat", "chat", "customer", "forwardchild", "forwardparent", "message", "phone"}
)
_SENT_STATES = frozenset({"published", "bounced"})


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


class _Text(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _Text()
    try:
        parser.feed(html[:_MAX_HTML_CHARS])
        parser.close()
    except (AssertionError, ValueError):
        pass  # broken markup: what was read up to there is kept
    text = re.sub(r"[ \t\xa0]+", " ", "".join(parser.parts))
    return re.sub(r"\n[ \n]*\n", "\n\n", text.replace(" \n", "\n")).strip()


def moment(value: object) -> datetime | None:
    """An ISO 8601 time with a zone."""
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def _title(value: object, otherwise: str) -> str:
    return str(value or "").strip()[:1024] or otherwise


def article_title(article: Mapping[str, Any]) -> str:
    return _title(article.get("name"), "Article")


def article_text(article: Mapping[str, Any]) -> str:
    body = html_to_text(str(article.get("text") or ""))
    return _clip(render_document(article_title(article), body=body))


def conversation_title(conversation: Mapping[str, Any]) -> str:
    return _title(conversation.get("subject"), "Conversation")


def conversation_text(
    conversation: Mapping[str, Any],
    threads: Sequence[Mapping[str, Any]],
    *,
    notes: bool,
    is_complete: bool = True,
) -> str:
    """Subject and the sent messages, and the internal notes if asked for. No names or
    addresses of people. Drafts, hidden messages, and event lines are never part of it."""
    entries: list[Entry] = []
    for thread in threads:
        kind = thread.get("type")
        if thread.get("state") not in _SENT_STATES or thread.get("status") == "spam":
            continue
        if kind == "note":
            if not notes:
                continue
            author = "Teammate [internal note]"
        elif kind in _THREAD_TYPES:
            creator = thread.get("createdBy")
            by_customer = isinstance(creator, Mapping) and creator.get("type") == "customer"
            author = "Customer" if by_customer else "Teammate"
        else:
            continue
        when = moment(thread.get("createdAt")) or _EPOCH
        entries.append(Entry(author, html_to_text(str(thread.get("body") or "")), when))
    text = _clip(render_document(conversation_title(conversation), entries=entries))
    return text if is_complete else text + MORE_NOTE


def _marker(values: list[object]) -> str:
    return hash_text(json.dumps(values, separators=(",", ":"), default=str))


def _link(value: object, otherwise: str) -> str:
    if isinstance(value, str) and len(value) <= 2000:
        try:
            parts = urlsplit(value)
        except ValueError:
            return otherwise
        if parts.scheme == "https" and parts.netloc:
            return value
    return otherwise


def _item(
    scope: Scope,
    access: ItemAccess,
    *,
    item_id: str,
    item_type: ExternalItemType,
    title: str,
    url: str,
    content_hash: str,
    updated_at: datetime | None,
) -> NormalizedExternalItem:
    public = access.mode is ItemAccessMode.public_in_source
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id,
        item_type=item_type,
        title=title,
        source_url=url,
        content_hash=content_hash,
        updated_at=updated_at or _EPOCH,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.org_wide if public else ExternalItemVisibility.restricted,
        access=access,
    )


def article_item(
    scope: Scope, article: Mapping[str, Any], access: ItemAccess
) -> NormalizedExternalItem:
    """From an entry of an article list, which has no text."""
    published, updated = article.get("lastPublishedAt"), article.get("updatedAt")
    return _item(
        scope,
        access,
        item_id=f"{ARTICLE}:{article['id']}",
        item_type=ExternalItemType.wiki_page,
        title=article_title(article),
        url=_link(article.get("publicUrl"), _APP),
        content_hash=_marker([article.get("name"), published, updated]),
        updated_at=moment(updated) or moment(published),
    )


def conversation_item(
    scope: Scope, row: Mapping[str, Any], access: ItemAccess, *, notes: bool
) -> NormalizedExternalItem:
    """The messages take more requests, so they are read only when these values change."""
    waiting = row.get("customerWaitingSince")
    since = waiting.get("time") if isinstance(waiting, Mapping) else None
    changed = [row.get("userUpdatedAt"), since, row.get("closedAt")]
    links = row.get("_links")
    web = links.get("web") if isinstance(links, Mapping) else None
    address = web.get("href") if isinstance(web, Mapping) else None
    times = [when for value in [*changed, row.get("createdAt")] if (when := moment(value))]
    return _item(
        scope,
        access,
        item_id=f"{CONVERSATION}:{row['id']}",
        item_type=ExternalItemType.thread,
        title=conversation_title(row),
        url=_link(address, _APP) if str(address).startswith(_APP) else _APP,
        content_hash=_marker(
            [row.get("subject"), row.get("threads"), row.get("preview"), *changed, notes]
        ),
        updated_at=max(times, default=None),
    )
