"""Guru cards to items and text. Pure functions."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, unquote
from uuid import UUID

from app.domains.connectors.providers.guru.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

APP_URL = "https://app.getguru.com/card/"
MAX_TEXT_CHARS = 1_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MARKDOWN = "data-ghq-card-content-markdown-content"
_BLOCKS = frozenset(
    "address article blockquote br div h1 h2 h3 h4 h5 h6 li ol p pre table tr ul".split()
)
_VOID = frozenset("area br col embed hr img input link meta source track wbr".split())
_STATES = {
    "TRUSTED": "Verified",
    "NEEDS_VERIFICATION": "Needs verification",
    "STALE": "Needs verification",
    "SYNCED_NO_VERIFICATION": "Synced from another system",
    "NONE": "Not verified",
}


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
        # Depth inside a markdown block, whose source replaces what it shows.
        self._markdown = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self._markdown:
            self._markdown += tag not in _VOID
            return
        if source := dict(attrs).get(_MARKDOWN):
            self.parts.append(f"\n{unquote(source)}\n")
            self._markdown = int(tag not in _VOID)
        elif tag in ("script", "style"):
            self._hidden += 1
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self._markdown:
            self._markdown -= tag not in _VOID
        elif tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden and not self._markdown:
            self.parts.append(data)


def html_to_text(html: object) -> str:
    """The text of a card; Markdown that is not HTML passes through."""
    parser = _Text()
    parser.feed(str(html or ""))
    parser.close()
    text = re.sub(r"[ \t\xa0]+", " ", "".join(parser.parts))
    return re.sub(r" ?\n[ \n]*\n ?", "\n\n", text).strip()


def timestamp(value: object) -> datetime:
    """An ISO time of Guru; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def card_title(card: Mapping[str, Any]) -> str:
    return str(card.get("preferredPhrase") or "").strip()[:1024] or f"Card {card['id']}"


def collection_of(card: Mapping[str, Any]) -> tuple[str, str]:
    """Id and name of the card's collection, empty when the card does not say."""
    found = card.get("collection")
    data: Mapping[str, Any] = found if isinstance(found, Mapping) else {}
    return str(data.get("id") or ""), str(data.get("name") or "")


def tag_names(card: Mapping[str, Any]) -> list[str]:
    tags = card.get("tags")
    rows = tags if isinstance(tags, list) else []
    return sorted(
        {str(tag["value"]) for tag in rows if isinstance(tag, Mapping) and tag.get("value")}
    )


def card_text(card: Mapping[str, Any], folders: Sequence[str]) -> str:
    text = render_document(
        card_title(card),
        fields={
            "Collection": collection_of(card)[1],
            "Folders": "; ".join(folders),
            "Tags": ", ".join(tag_names(card)),
            "Verification": _STATES.get(str(card.get("verificationState"))),
        },
        body=html_to_text(card.get("content")),
    )
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def card_url(card: Mapping[str, Any]) -> str:
    slug = str(card.get("slug") or "")
    if not re.fullmatch(r"[^\s?#]{1,500}", slug) or ".." in slug:
        slug = str(card["id"])
    return APP_URL + quote(slug, safe="/-_.~%")[:1900]


def card_item(
    scope: Scope, card: Mapping[str, Any], folders: Sequence[str], access: ItemAccess
) -> NormalizedExternalItem:
    collection_id, _ = collection_of(card)
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=str(card["id"]),
        provider_parent_id=collection_id or None,
        item_type=ExternalItemType.wiki_page,
        title=card_title(card),
        source_url=card_url(card),
        content_hash=hash_text(card_text(card, folders)),
        updated_at=timestamp(card.get("lastModified")),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        metadata={"verification_state": str(card.get("verificationState") or "")},
        access=access,
    )
