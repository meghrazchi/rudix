"""Front JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.front.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

ARTICLE = "article"
CONVERSATION = "conversation"
MAX_TEXT_CHARS = 1_000_000
MORE_NOTE = "\n[Only the first part of this conversation was read.]\n"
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


def moment(value: object) -> datetime | None:
    """A Unix time of Front in seconds."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return datetime.fromtimestamp(value, UTC)
    except (OverflowError, OSError, ValueError):
        return None


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def article_title(article: Mapping[str, Any]) -> str:
    return str(article.get("name") or "").strip()[:1024] or "Article"


def article_text(article: Mapping[str, Any]) -> str:
    body = html_to_text(str(article.get("content") or ""))
    return _clip(render_document(article_title(article), body=body))


def conversation_title(conversation: Mapping[str, Any]) -> str:
    return str(conversation.get("subject") or "").strip()[:1024] or "Conversation"


def conversation_marker(conversation: Mapping[str, Any], *, comments: bool) -> str:
    """What changes when the text of a conversation may have changed. The text itself takes
    at least one more request for every conversation, so it is read only then."""
    links = conversation.get("_links")
    related = links.get("related") if isinstance(links, Mapping) else None
    last = related.get("last_message") if isinstance(related, Mapping) else None
    values = [conversation.get("subject"), last, conversation.get("updated_at"), comments]
    return json.dumps(values, separators=(",", ":"))


def _message_text(message: Mapping[str, Any]) -> str:
    return html_to_text(str(message.get("body") or "")) or str(message.get("text") or "")


def conversation_text(
    conversation: Mapping[str, Any],
    messages: Sequence[Mapping[str, Any]],
    comments: Sequence[Mapping[str, Any]] | None,
    *,
    is_complete: bool = True,
) -> str:
    """Subject, the messages, and, if ``comments`` is given, the internal comments. No names or
    addresses of people. Drafts are never part of it."""
    entries: list[Entry] = []
    for message in messages:
        if message.get("draft_mode") or message.get("is_draft"):
            continue
        # An internal message is team talk, like a comment.
        if message.get("type") == "internal" and comments is None:
            continue
        author = "Customer" if message.get("is_inbound") is True else "Teammate"
        when = moment(message.get("created_at")) or _EPOCH
        entries.append(Entry(author, _message_text(message), when))
    for comment in comments or ():
        when = moment(comment.get("posted_at")) or _EPOCH
        entries.append(Entry("Teammate [internal comment]", str(comment.get("body") or ""), when))
    text = _clip(render_document(conversation_title(conversation), entries=entries))
    return text if is_complete else text + MORE_NOTE


def _item(
    scope: Scope,
    access: ItemAccess,
    *,
    kind: str,
    number: str,
    item_type: ExternalItemType,
    title: str,
    content_hash: str,
    updated_at: datetime | None,
) -> NormalizedExternalItem:
    public = access.mode is ItemAccessMode.public_in_source
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=f"{kind}:{number}",
        item_type=item_type,
        title=title,
        source_url=f"https://app.frontapp.com/open/{number}",
        content_hash=content_hash,
        updated_at=updated_at or _EPOCH,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.org_wide if public else ExternalItemVisibility.restricted,
        access=access,
    )


def article_item(
    scope: Scope, article_id: str, article: Mapping[str, Any], access: ItemAccess
) -> NormalizedExternalItem:
    return _item(
        scope,
        access,
        kind=ARTICLE,
        number=article_id,
        item_type=ExternalItemType.wiki_page,
        title=article_title(article),
        content_hash=hash_text(article_text(article)),
        updated_at=moment(article.get("updated_at")),
    )


def conversation_item(
    scope: Scope, conversation: Mapping[str, Any], access: ItemAccess, *, comments: bool
) -> NormalizedExternalItem:
    return _item(
        scope,
        access,
        kind=CONVERSATION,
        number=str(conversation["id"]),
        item_type=ExternalItemType.thread,
        title=conversation_title(conversation),
        content_hash=hash_text(conversation_marker(conversation, comments=comments)),
        updated_at=moment(conversation.get("updated_at")),
    )
