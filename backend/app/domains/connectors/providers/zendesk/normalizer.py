"""Zendesk JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.zendesk.config import Settings
from app.domains.connectors.providers.zendesk.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
UNKNOWN_AUTHOR = "Unknown author"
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


class _Text(HTMLParser):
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
    """An ISO time of Zendesk; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def article_title(article: Mapping[str, Any]) -> str:
    return str(article.get("title") or "").strip()[:1024] or f"Article {int(article['id'])}"


def article_text(article: Mapping[str, Any]) -> str:
    body = html_to_text(str(article.get("body") or ""))
    return _clip(render_document(article_title(article), body=body))


def ticket_title(ticket: Mapping[str, Any]) -> str:
    return str(ticket.get("subject") or "").strip()[:1024] or f"Ticket {int(ticket['id'])}"


def _value(value: object) -> str | None:
    if isinstance(value, list):
        return ", ".join(sorted(str(entry) for entry in value)) or None
    if isinstance(value, bool):
        return "yes" if value else "no"
    return None if value is None else str(value)


def _ticket_fields(
    ticket: Mapping[str, Any], settings: Settings, field_names: Mapping[str, str]
) -> dict[str, str | None]:
    keys = {"created": "created_at"}
    fields = {
        name.capitalize(): _value(ticket.get(keys.get(name, name)))
        for name in settings.ticket_fields
    }
    values = {str(f.get("id")): f.get("value") for f in ticket.get("custom_fields") or []}
    for field_id in settings.custom_field_ids:
        if field_id in field_names:
            fields[field_names[field_id]] = _value(values.get(field_id))
    return fields


def ticket_text(
    ticket: Mapping[str, Any],
    comments: Sequence[Mapping[str, Any]],
    names: Mapping[object, str],
    settings: Settings,
    field_names: Mapping[str, str],
) -> str:
    """Subject, chosen fields, and the comments. Internal notes only when switched on."""
    entries: list[Entry] = []
    for comment in comments:
        public = comment.get("public") is True
        if not public and not settings.internal_notes:
            continue
        author = names.get(comment.get("author_id"), UNKNOWN_AUTHOR)
        text = str(comment.get("plain_body") or "") or html_to_text(
            str(comment.get("html_body") or "")
        )
        entries.append(
            Entry(
                author if public else f"{author} [internal note]",
                text,
                timestamp(comment.get("created_at")),
            )
        )
    return _clip(
        render_document(
            ticket_title(ticket),
            fields=_ticket_fields(ticket, settings, field_names),
            entries=entries,
        )
    )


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
    article_id = int(article["id"])
    url = str(article.get("html_url") or "")
    if not url.startswith("https://") or len(url) > 2048:
        url = f"https://{settings.subdomain}.zendesk.com/hc/articles/{article_id}"
    return _item(
        scope,
        access,
        provider_item_id=f"article:{article_id}",
        item_type=ExternalItemType.wiki_page,
        title=article_title(article),
        url=url,
        text=article_text(article),
        updated_at=timestamp(article.get("updated_at")),
        metadata={"locale": article.get("locale"), "section_id": article.get("section_id")},
    )


def ticket_item(
    scope: Scope,
    settings: Settings,
    ticket: Mapping[str, Any],
    text: str,
    access: ItemAccess,
) -> NormalizedExternalItem:
    ticket_id = int(ticket["id"])
    return _item(
        scope,
        access,
        provider_item_id=f"ticket:{ticket_id}",
        item_type=ExternalItemType.issue,
        title=ticket_title(ticket),
        url=f"https://{settings.subdomain}.zendesk.com/agent/tickets/{ticket_id}",
        text=text,
        updated_at=timestamp(ticket.get("updated_at")),
        metadata={
            "status": ticket.get("status"),
            "group_id": ticket.get("group_id"),
            "brand_id": ticket.get("brand_id"),
        },
    )
