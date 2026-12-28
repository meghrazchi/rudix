"""Intercom JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.intercom.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

ARTICLE = "article"
INTERNAL = "internal"
CONVERSATION = "conversation"
UNREAD_NOTE = "\n[The answers could not be read.]\n"
MAX_TEXT_CHARS = 1_000_000
# Parts that can carry a message of the customer or an answer to them. Notes are left out.
MESSAGE_PARTS = ("comment", "open", "close", "assignment", "assign_and_reopen", "quick_reply")
_NAMES = {ARTICLE: "Article", INTERNAL: "Internal article", CONVERSATION: "Conversation"}
_BLOCKS = frozenset(
    "address article blockquote br div dl dt dd figure h1 h2 h3 h4 h5 h6 hr li ol p pre "
    "section table tr ul".split()
)


@dataclass(frozen=True)
class Scope:
    """Whose item this is, and where the workspace is opened."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None
    workspace_url: str


class _Text(SafeHTMLParser):
    """Attributes are dropped: image addresses are signed anew on every read."""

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


def html_to_text(html: object) -> str:
    parser = _Text()
    parser.feed(str(html or ""))
    parser.close()
    text = re.sub(r"[ \t\xa0]+", " ", "".join(parser.parts))
    return re.sub(r" ?\n[ \n]*\n ?", "\n\n", text).strip()


def moment(value: object) -> datetime:
    """A Unix time; the epoch when it is absent, so hashes stay stable."""
    try:
        return datetime.fromtimestamp(int(value), UTC)  # type: ignore[call-overload,no-any-return]
    except (TypeError, ValueError, OverflowError, OSError):
        return datetime.fromtimestamp(0, UTC)


def record_id(record: Mapping[str, Any]) -> int:
    value = str(record.get("id"))
    if not (value.isascii() and value.isdecimal()):
        raise ConnectorProviderUnavailableError("Intercom sent a record without an id")
    return int(value)


def title_of(kind: str, record: Mapping[str, Any]) -> str:
    source = record.get("source")
    subject = source.get("subject") if isinstance(source, dict) else None
    title = html_to_text(record.get("title") or subject)
    return " ".join(title.split())[:1024].strip() or f"{_NAMES[kind]} {record_id(record)}"


def text_of(kind: str, record: Mapping[str, Any]) -> str:
    if kind == CONVERSATION:
        text = render_document(title_of(kind, record), entries=_messages(record))
    else:
        parts = (html_to_text(record.get("description")), html_to_text(record.get("body")))
        text = render_document(title_of(kind, record), body="\n\n".join(filter(None, parts)))
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def _messages(conversation: Mapping[str, Any]) -> list[Entry]:
    """The opening message and the answers, without notes and without who the customer is."""
    source = conversation.get("source")
    listed = conversation.get("conversation_parts")
    parts = listed.get("conversation_parts") if isinstance(listed, dict) else None
    messages = []
    if isinstance(source, dict):
        messages.append({**source, "created_at": conversation.get("created_at")})
    for part in parts if isinstance(parts, list) else []:
        if isinstance(part, dict) and part.get("part_type") in MESSAGE_PARTS:
            messages.append(part)
    return [
        Entry(_author(m.get("author")), html_to_text(m.get("body")), moment(m.get("created_at")))
        for m in messages
        if m.get("redacted") is not True
    ]


def _author(author: object) -> str:
    kind = author.get("type") if isinstance(author, dict) else None
    if isinstance(author, dict) and kind == "admin":
        return str(author.get("name") or "").strip() or "Teammate"
    return "Bot" if kind == "bot" else "Customer"


def item_of(
    scope: Scope,
    kind: str,
    record: Mapping[str, Any],
    access: ItemAccess,
    *,
    is_complete: bool = True,
) -> NormalizedExternalItem:
    """``is_complete`` is False for a record that is only known from a list."""
    text = text_of(kind, record)
    if not is_complete:
        # Another hash than that of the whole text, and the same one in every run.
        text += UNREAD_NOTE
    number = record_id(record)
    public = access.mode is ItemAccessMode.public_in_source
    metadata: dict[str, Any] = {}
    if kind != CONVERSATION:
        metadata = {"locale": record.get("default_locale") or record.get("locale")}
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=f"{kind}:{number}",
        item_type=ExternalItemType.thread if kind == CONVERSATION else ExternalItemType.wiki_page,
        title=title_of(kind, record),
        source_url=_url(scope, kind, number, record.get("url")),
        content_hash=hash_text(text),
        updated_at=moment(record.get("updated_at")),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.org_wide if public else ExternalItemVisibility.restricted,
        metadata=metadata,
        access=access,
    )


def _url(scope: Scope, kind: str, number: int, public: object) -> str:
    if kind == CONVERSATION:
        return f"{scope.workspace_url}/conversations/{number}"
    if kind == ARTICLE and isinstance(public, str):
        if public.startswith("https://") and len(public) <= 2048:
            return public
    # Intercom documents no address of its own for these; this opens Knowledge.
    return f"{scope.workspace_url}/knowledge-hub#{kind}-{number}"
