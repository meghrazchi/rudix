"""Graph messages to thread text and items. Pure functions."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit
from uuid import UUID

from app.domains.connectors.providers.microsoft_teams.access import thread_access
from app.domains.connectors.providers.microsoft_teams.config import ChannelRef, is_message_id
from app.domains.connectors.providers.microsoft_teams.registration import PROVIDER_KEY
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

_BLOCK_TAGS = frozenset(
    "p div br li ul ol tr table blockquote pre codeblock h1 h2 h3 h4 h5 h6 hr".split()
)
_CODE_TAGS = frozenset({"pre", "codeblock"})
_SKIPPED_TAGS = frozenset({"script", "style", "attachment"})
_WEB_HOSTS = frozenset({"teams.microsoft.com", "teams.cloud.microsoft"})
_TITLE_LENGTH = 120
_UNTITLED = "Channel thread"


@dataclass(frozen=True)
class Thread:
    """A post with all its replies."""

    channel: ChannelRef
    root: dict[str, Any]
    replies: tuple[dict[str, Any], ...]

    @property
    def id(self) -> str:
        return message_id(self.root)

    @property
    def item_id(self) -> str:
        return self.channel.item_id(self.id)

    @property
    def last_modified(self) -> datetime:
        """Latest change of the post or a reply: creation, edit, deletion, or reaction."""
        return max(_modified(message) for message in (self.root, *self.replies))


@dataclass(frozen=True)
class ItemContext:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


class _TextParser(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._code = 0
        self._skipped = 0
        self._links: list[tuple[str, int]] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")
        if tag in _CODE_TAGS:
            self._code += 1
        elif tag in _SKIPPED_TAGS:
            self._skipped += 1
        elif tag == "li":
            self.parts.append("- ")
        elif tag in {"td", "th"}:
            self.parts.append(" ")
        elif tag == "emoji":
            self.parts.append(values.get("alt") or "")
        elif tag == "a":
            self._links.append((values.get("href") or "", len(self.parts)))

    def handle_endtag(self, tag: str) -> None:
        if tag in _CODE_TAGS:
            self._code = max(0, self._code - 1)
        elif tag in _SKIPPED_TAGS:
            self._skipped = max(0, self._skipped - 1)
        elif tag == "a" and self._links:
            href, start = self._links.pop()
            label = "".join(self.parts[start:]).strip()
            if _is_web_link(href) and href != label:
                self.parts.append(f" ({href})")
        if tag in _BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._skipped:
            return
        self.parts.append(data if self._code else " ".join(f"|{data}|".split())[1:-1])


def _is_web_link(value: object) -> bool:
    return isinstance(value, str) and value.lower().startswith(("https://", "http://"))


def html_to_text(content: str) -> str:
    parser = _TextParser()
    parser.feed(content)
    parser.close()
    lines = [line.rstrip() for line in "".join(parser.parts).split("\n")]
    return "\n".join(line for line in lines if line.strip())


def parse_time(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ConnectorContentError("Microsoft Graph sent a message without a valid time") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def message_id(message: dict[str, Any]) -> str:
    value = message.get("id")
    if not is_message_id(value):
        raise ConnectorContentError("Microsoft Graph sent a message without a valid id")
    return str(value)


def root_id(message: dict[str, Any]) -> str:
    """The post a changed message belongs to: its parent for a reply, else itself."""
    if message.get("replyToId"):
        return message_id({"id": message["replyToId"]})
    return message_id(message)


def _modified(message: dict[str, Any]) -> datetime:
    times = [message.get("lastModifiedDateTime") or message.get("createdDateTime")]
    if message.get("deletedDateTime"):
        times.append(message["deletedDateTime"])
    return max(parse_time(value) for value in times)


def _is_visible(message: dict[str, Any]) -> bool:
    """A message people wrote that is still shown: no event, deletion, or policy block."""
    if message.get("messageType") != "message" or message.get("deletedDateTime"):
        return False
    violation = message.get("policyViolation")
    action = violation.get("dlpAction") if isinstance(violation, dict) else None
    return "blockaccess" not in str(action or "").lower()


def _author(message: dict[str, Any]) -> str:
    sender = message.get("from")
    for kind in ("user", "application", "device"):
        identity = sender.get(kind) if isinstance(sender, dict) else None
        name = identity.get("displayName") if isinstance(identity, dict) else None
        if isinstance(name, str) and name.strip():
            return " ".join(name.split())
    return "Unknown"


def _file_lines(message: dict[str, Any]) -> list[str]:
    """Shared files as name and link; the files themselves come through SharePoint."""
    lines = []
    for attachment in message.get("attachments") or []:
        if not isinstance(attachment, dict) or attachment.get("contentType") != "reference":
            continue
        url = attachment.get("contentUrl")
        if _is_web_link(url):
            name = " ".join(str(attachment.get("name") or "file").split())
            lines.append(f"File: {name} ({url})")
    return lines


def message_text(message: dict[str, Any]) -> str:
    if not _is_visible(message):
        return ""
    body = message.get("body")
    body = body if isinstance(body, dict) else {}
    content = str(body.get("content") or "")
    text = content if body.get("contentType") == "text" else html_to_text(content)
    subject = " ".join(str(message.get("subject") or "").split())
    return "\n".join(part for part in (subject, text.strip(), *_file_lines(message)) if part)


def _stable_link(channel: ChannelRef, thread_id: str) -> str:
    return (
        f"https://teams.microsoft.com/l/message/{quote(channel.channel_id, safe='')}/{thread_id}"
        f"?groupId={channel.team_id}&parentMessageId={thread_id}"
    )


def _source_url(thread: Thread) -> str:
    url = str(thread.root.get("webUrl") or "")
    if len(url) <= 2048 and url.startswith("https://") and urlsplit(url).netloc in _WEB_HOSTS:
        return url
    return _stable_link(thread.channel, thread.id)


def thread_title(text: str) -> str:
    line = text.split("\n", 1)[0].strip() or _UNTITLED
    return line if len(line) <= _TITLE_LENGTH else f"{line[: _TITLE_LENGTH - 3].rstrip()}..."


def render_thread(thread: Thread) -> tuple[str, str] | None:
    """Title and document text, or None when nothing readable is left."""
    entries = []
    for message in sorted((thread.root, *thread.replies), key=lambda m: int(message_id(m))):
        if text := message_text(message):
            created = parse_time(message.get("createdDateTime"))
            entries.append(Entry(author=_author(message), text=text, created_at=created))
    if not entries:
        return None
    title = thread_title(entries[0].text)
    # The link also keeps equal posts in two teams apart: equal files share one document.
    fields = {"Link": _stable_link(thread.channel, thread.id)}
    return title, render_document(title, fields=fields, entries=entries)


def build_item(
    thread: Thread, rendered: tuple[str, str], *, context: ItemContext, channel_name: str
) -> NormalizedExternalItem:
    title, text = rendered
    access = thread_access(thread.channel.team_id)
    return NormalizedExternalItem(
        organization_id=context.organization_id,
        connection_id=context.connection_id,
        external_source_id=context.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=thread.item_id,
        provider_parent_id=thread.channel.key,
        item_type=ExternalItemType.thread,
        title=title,
        source_url=_source_url(thread),
        content_hash=hash_text(text),
        updated_at=thread.last_modified,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
        metadata={
            "team_id": thread.channel.team_id,
            "channel_id": thread.channel.channel_id,
            "channel_name": channel_name,
            "reply_count": sum(1 for reply in thread.replies if _is_visible(reply)),
        },
    )
