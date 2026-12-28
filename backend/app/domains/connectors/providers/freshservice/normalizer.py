"""Freshservice JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.freshservice.config import Settings
from app.domains.connectors.providers.freshservice.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

UNREAD_NOTE = "\n[Some of the conversation could not be read.]\n"
MAX_TEXT_CHARS = 1_000_000
STATUS_NAMES = {2: "Open", 3: "Pending", 4: "Resolved", 5: "Closed"}
PRIORITY_NAMES = {1: "Low", 2: "Medium", 3: "High", 4: "Urgent"}
# A forwarded mail went to third parties; the requester may never have seen it.
FORWARD_SOURCE = 6
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_BLOCKS = frozenset(
    "address article blockquote br div dl dt dd figure h1 h2 h3 h4 h5 h6 hr li ol p pre "
    "section table tr ul".split()
)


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
    parser.feed(html)
    parser.close()
    text = re.sub(r"[ \t\xa0]+", " ", "".join(parser.parts))
    return re.sub(r" ?\n[ \n]*\n ?", "\n\n", text).strip()


def timestamp(value: object) -> datetime:
    """An ISO time of Freshservice; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def _body(row: Mapping[str, Any], html: str, plain: str) -> str:
    return html_to_text(str(row.get(html) or "")) or str(row.get(plain) or "").strip()


def article_title(article: Mapping[str, Any]) -> str:
    return str(article.get("title") or "").strip()[:1024] or f"Article {article['id']}"


def article_text(article: Mapping[str, Any]) -> str:
    link = str(article.get("url") or "")
    return _clip(
        render_document(
            article_title(article),
            fields={"External article": link or None},
            body=_body(article, "description", "description_text"),
        )
    )


def ticket_title(ticket: Mapping[str, Any]) -> str:
    return str(ticket.get("subject") or "").strip()[:1024] or f"Ticket {ticket['id']}"


def ticket_text(
    ticket: Mapping[str, Any],
    conversations: Sequence[Mapping[str, Any]],
    settings: Settings,
    *,
    is_complete: bool = True,
) -> str:
    """Subject, a few fields, the question, and the replies. No names or addresses of people;
    private notes only when switched on. A note at the end tells when replies are missing."""
    entries: list[Entry] = []
    for entry in conversations:
        # Anything not clearly public counts as private.
        private = entry.get("private") is not False or entry.get("source") == FORWARD_SOURCE
        if private and not settings.private_notes:
            continue
        author = "Requester" if entry.get("incoming") is True else "Agent"
        entries.append(
            Entry(
                f"{author} [private note]" if private else author,
                _body(entry, "body", "body_text"),
                timestamp(entry.get("created_at")),
            )
        )
    status = ticket.get("status")
    priority = ticket.get("priority")
    fields = {
        "Status": STATUS_NAMES.get(status, "Other") if isinstance(status, int) else None,
        "Priority": PRIORITY_NAMES.get(priority) if isinstance(priority, int) else None,
        "Type": str(ticket["type"]) if ticket.get("type") else None,
    }
    text = _clip(
        render_document(
            ticket_title(ticket),
            fields=fields,
            body=_body(ticket, "description", "description_text"),
            entries=entries,
        )
    )
    return text if is_complete else text + UNREAD_NOTE


def _item(
    scope: Scope,
    access: ItemAccess,
    *,
    provider_item_id: str,
    item_type: ExternalItemType,
    title: str,
    url: str,
    text: str,
    updated_at: datetime,
    metadata: dict[str, Any],
) -> NormalizedExternalItem:
    public = access.mode is ItemAccessMode.public_in_source
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=provider_item_id,
        item_type=item_type,
        title=title,
        source_url=url,
        content_hash=hash_text(text),
        updated_at=updated_at,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.org_wide if public else ExternalItemVisibility.restricted,
        metadata=metadata,
        access=access,
    )


def article_item(
    scope: Scope, settings: Settings, article: Mapping[str, Any], access: ItemAccess
) -> NormalizedExternalItem:
    return _item(
        scope,
        access,
        provider_item_id=f"article:{article['id']}",
        item_type=ExternalItemType.wiki_page,
        title=article_title(article),
        url=f"{settings.account.base_url}/support/solutions/articles/{article['id']}",
        text=article_text(article),
        updated_at=timestamp(article.get("updated_at")),
        metadata={"folder_id": article.get("folder_id")},
    )


def ticket_item(
    scope: Scope,
    settings: Settings,
    ticket: Mapping[str, Any],
    text: str,
    access: ItemAccess,
) -> NormalizedExternalItem:
    return _item(
        scope,
        access,
        provider_item_id=f"ticket:{ticket['id']}",
        item_type=ExternalItemType.issue,
        title=ticket_title(ticket),
        url=f"{settings.account.base_url}/a/tickets/{ticket['id']}",
        text=text,
        updated_at=timestamp(ticket.get("updated_at")),
        metadata={"status": ticket.get("status")},
    )
