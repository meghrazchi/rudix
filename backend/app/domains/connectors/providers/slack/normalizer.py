"""Slack JSON to text and items. Pure functions: the same messages give the same bytes."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.slack.access import (
    channel_access,
    is_direct_message,
    is_private,
)
from app.domains.connectors.providers.slack.config import CHANNEL_ID
from app.domains.connectors.providers.slack.directory import Directory
from app.domains.connectors.providers.slack.timeline import is_ts, ts_time
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.domains.connectors.sdk.html_text import unescape
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

Message = dict[str, Any]

_HUMAN_SUBTYPES = frozenset({None, "file_share", "me_message", "thread_broadcast"})
_FILE_MODES = frozenset({"hosted", "snippet"})
FILE_MIME_TYPES = frozenset(
    {
        "application/json",
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "text/csv",
        "text/plain",
    }
)
_FILE_ID = re.compile(r"F[A-Z0-9]{2,63}")
_MARKUP = re.compile(r"<([^<>]*)>")
_TITLE_LENGTH = 80


@dataclass(frozen=True)
class Channel:
    id: str
    name: str
    private: bool


@dataclass(frozen=True)
class Origin:
    """What every item of a run shares."""

    organization_id: str
    connection_id: str
    external_source_id: str | None
    team_id: str
    site: str | None

    def link(self, channel_id: str, ts: str) -> str:
        if self.site is None:
            return f"https://app.slack.com/client/{self.team_id}/{channel_id}"
        return f"{self.site}/archives/{channel_id}/p{ts.replace('.', '')}"


@dataclass(frozen=True)
class Document:
    """A thread, or the messages of one day that got no reply."""

    item_id: str
    title: str
    text: str
    first_ts: str
    updated_at: datetime
    message_count: int


def thread_id(channel_id: str, ts: str) -> str:
    return f"thread:{channel_id}:{ts}"


def day_id(channel_id: str, day: object) -> str:
    return f"day:{channel_id}:{day}"


def file_id(channel_id: str, raw_id: str) -> str:
    return f"file:{channel_id}:{raw_id}"


def is_human(message: Message) -> bool:
    """A message typed by a person: no bots, no joins, no renames, no deleted parents."""
    user = message.get("user")
    return (
        message.get("subtype") in _HUMAN_SUBTYPES
        and not message.get("bot_id")
        and not message.get("hidden")
        and isinstance(user, str)
        and user not in ("", "USLACKBOT")
    )


def plain_text(text: object, directory: Directory) -> str:
    """Slack markup as readable text: names instead of ids, links with their address."""
    if not isinstance(text, str):
        return ""

    def replace(match: re.Match[str]) -> str:
        target, _, label = match.group(1).partition("|")
        if target.startswith("@"):
            return f"@{directory.name(target[1:])}"
        if target.startswith("#"):
            return f"#{label or target[1:]}"
        if target.startswith("!"):
            return label or f"@{target[1:].split('^')[0]}"
        if label and label != target and not target.endswith(f":{label}"):
            return f"{label} ({target})"
        return target.removeprefix("mailto:").removeprefix("tel:")

    return unescape(_MARKUP.sub(replace, text))


def _updated_at(messages: Iterable[Message]) -> datetime:
    stamps = [message["ts"] for message in messages]
    for message in messages:
        edited = message.get("edited")
        if isinstance(edited, dict) and is_ts(edited.get("ts")):
            stamps.append(edited["ts"])
    return ts_time(max(stamps))


def _document(
    item_id: str, channel: Channel, messages: list[Message], directory: Directory, day: str | None
) -> Document | None:
    spoken = [
        (message, text)
        for message in sorted(messages, key=lambda m: str(m["ts"]))
        if is_human(message) and (text := plain_text(message.get("text"), directory).strip())
    ]
    if not spoken:
        return None
    kept = [message for message, _ in spoken]
    if day is None:
        opening = " ".join(spoken[0][1].split())
        if len(opening) > _TITLE_LENGTH:
            opening = opening[: _TITLE_LENGTH - 3].rstrip() + "..."
        title = f"#{channel.name}: {opening}"
    else:
        title = f"#{channel.name} on {day}"
    text = render_document(
        title,
        fields={"Slack channel": f"#{channel.name}"},
        entries=[
            Entry(directory.name(message["user"]), words, ts_time(message["ts"]))
            for message, words in spoken
        ],
    )
    return Document(
        item_id=item_id,
        title=title,
        text=text,
        first_ts=kept[0]["ts"],
        updated_at=_updated_at(kept),
        message_count=len(kept),
    )


def thread_document(
    channel: Channel, ts: str, messages: list[Message], directory: Directory
) -> Document | None:
    return _document(thread_id(channel.id, ts), channel, messages, directory, None)


def day_document(
    channel: Channel, day: str, messages: list[Message], directory: Directory
) -> Document | None:
    return _document(day_id(channel.id, day), channel, messages, directory, day)


def _channel_metadata(channel: Channel) -> dict[str, Any]:
    return {
        "channel_id": channel.id,
        "channel_name": channel.name,
        "channel_type": "private" if channel.private else "public",
    }


def _item(origin: Origin, channel: Channel, **values: Any) -> NormalizedExternalItem:
    access = channel_access(channel.id)
    source = origin.external_source_id
    return NormalizedExternalItem(
        organization_id=UUID(origin.organization_id),
        connection_id=UUID(origin.connection_id),
        external_source_id=UUID(source) if source else None,
        provider_key="slack",
        sync_version=1,
        root_provider_item_id=channel.id,
        visibility=ExternalItemVisibility.restricted,
        access=access,
        acl_hash=access.digest(),
        permissions={"channel_id": channel.id},
        **values,
    )


def document_item(origin: Origin, channel: Channel, document: Document) -> NormalizedExternalItem:
    return _item(
        origin,
        channel,
        provider_item_id=document.item_id,
        item_type=ExternalItemType.thread,
        title=document.title,
        source_url=origin.link(channel.id, document.first_ts),
        content_hash=hash_text(document.text),
        updated_at=document.updated_at,
        mime_type="text/plain",
        metadata={**_channel_metadata(channel), "message_count": document.message_count},
    )


def readable_file(raw: Any, max_bytes: int) -> bool:
    """A file that Slack itself hosts, in a format Rudix reads, within the size limit."""
    if not isinstance(raw, dict):
        return False
    size = raw.get("size")
    return (
        isinstance(raw.get("id"), str)
        and _FILE_ID.fullmatch(raw["id"]) is not None
        and raw.get("mode") in _FILE_MODES
        and not raw.get("is_external")
        and raw.get("file_access") in (None, "visible")
        and raw.get("mimetype") in FILE_MIME_TYPES
        and isinstance(size, int)
        and 0 < size <= max_bytes
    )


def file_name(raw: dict[str, Any]) -> str:
    names = (raw.get("name"), raw.get("title"))
    name = next((n.strip() for n in names if isinstance(n, str) and n.strip()), raw["id"])
    return name[-255:]


def file_item(
    origin: Origin, channel: Channel, message: Message, raw: dict[str, Any]
) -> NormalizedExternalItem:
    created = ts_time(message["ts"])
    return _item(
        origin,
        channel,
        provider_item_id=file_id(channel.id, raw["id"]),
        # The channel, not the thread: a first reply moves a message from its day to a thread.
        provider_parent_id=channel.id,
        item_type=ExternalItemType.attachment,
        title=file_name(raw),
        source_url=origin.link(channel.id, message["ts"]),
        # Slack gives no checksum. A file keeps its id; only snippets can be edited.
        content_hash=hash_dict(
            {key: raw.get(key) for key in ("id", "size", "mimetype", "edit_timestamp")}
        ),
        updated_at=created,
        mime_type=raw["mimetype"],
        metadata=_channel_metadata(channel),
    )


def channel_source(raw: Any, *, include_private: bool) -> ExternalSource | None:
    """A channel as a choice for the admin."""
    if not isinstance(raw, dict) or is_direct_message(raw):
        return None
    channel_id, private = str(raw.get("id") or ""), is_private(raw)
    if CHANNEL_ID.fullmatch(channel_id) is None or (private and not include_private):
        return None
    invited = raw.get("is_member") is not False
    name = str(raw.get("name") or "").strip() or channel_id
    return ExternalSource(
        provider_source_id=channel_id,
        name=name if invited else f"{name} (invite the Slack app first)",
        source_type="private_channel" if private else "public_channel",
        metadata={
            "selectable": invited,
            "shared_with_other_organizations": bool(raw.get("is_ext_shared")),
        },
    )
