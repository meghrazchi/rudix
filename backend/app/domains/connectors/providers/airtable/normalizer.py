"""Airtable records to text and ``NormalizedExternalItem``. Pure functions.

One record is one item: an answer then cites and opens exactly the record it comes from, and an
edit writes one small document again instead of a block of neighbours.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.airtable.config import (
    FILE_PATTERN,
    RECORD_PATTERN,
    Settings,
)
from app.domains.connectors.providers.airtable.registration import PROVIDER_KEY
from app.domains.connectors.providers.airtable.schema import Base, Table, one_line
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
UNKNOWN_AUTHOR = "Unknown author"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Addresses of files are signed anew every time and say nothing.
_FILE_URL = r"https?://(?:[a-z0-9-]+\.)*airtableusercontent\.com[^\s()\"<>]*"
_FILE_ADDRESS = re.compile(rf"\s*\({_FILE_URL}\)|{_FILE_URL}", re.IGNORECASE)
_MENTION = re.compile(r"@\[(usr[A-Za-z0-9]{14})\]")


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class Content:
    """The filled fields of a record, ready to be written out with its comments."""

    title: str
    fields: tuple[tuple[str, str], ...]

    def text(self, comments: Iterable[Entry] = ()) -> str:
        text = render_document(self.title, fields=dict(self.fields), entries=comments)
        return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def timestamp(value: object) -> datetime:
    """A time of Airtable; the epoch when it is absent, so texts stay the same."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def record_id(record: Mapping[str, Any]) -> str:
    """Without an id a page is not complete, so nothing may be concluded from it."""
    text = str(record.get("id"))
    if re.fullmatch(RECORD_PATTERN, text) is None:
        raise ConnectorProviderUnavailableError("Airtable left out the id of a record.")
    return text


def values_of(record: Mapping[str, Any]) -> dict[str, Any]:
    fields = record.get("fields")
    if not isinstance(fields, dict):
        raise ConnectorProviderUnavailableError("Airtable left out the fields of a record.")
    return fields


def record_content(base: Base, table: Table, record: Mapping[str, Any]) -> Content | None:
    """None for an empty row, which every new table has."""
    values = {name: value for name, value in values_of(record).items() if value is not None}
    filled = {
        field_id: (name, text)
        for field_id, name in table.text_fields
        if (text := _FILE_ADDRESS.sub("", str(values.get(field_id, ""))).strip())
    }
    if not filled:
        return None
    title = one_line(filled.get(table.primary_id, ("", ""))[1])[:1024]
    fields = {"Base": base.name, "Table": table.name}
    for name, text in filled.values():
        fields[f"{name} (field)" if name in fields else name] = text
    return Content(title or f"Record {record_id(record)}", tuple(fields.items()))


def comment_entries(comments: Iterable[Mapping[str, Any]]) -> list[Entry]:
    """Comments in the order they were written, with names instead of ids of people."""
    ordered = sorted(comments, key=lambda c: (str(c.get("createdTime")), str(c.get("id"))))
    return [
        Entry(
            _name(comment.get("author"), "name") or UNKNOWN_AUTHOR,
            _with_names(comment),
            timestamp(comment.get("createdTime")),
        )
        for comment in ordered
    ]


def _name(person: Any, key: str) -> str:
    return one_line(person.get(key)) if isinstance(person, dict) else ""


def _with_names(comment: Mapping[str, Any]) -> str:
    mentioned = comment.get("mentioned")
    people = mentioned if isinstance(mentioned, dict) else {}

    def named(match: re.Match[str]) -> str:
        return f"@{_name(people.get(match[1]), 'displayName') or 'somebody'}"

    return _MENTION.sub(named, str(comment.get("text") or ""))


def _normalized(
    scope: Scope,
    base: Base,
    table: Table,
    record: Mapping[str, Any],
    *,
    kind: ExternalItemType,
    item_id: str,
    title: str,
    content_hash: str,
    parent: str | None = None,
    mime_type: str = "text/plain",
) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id,
        provider_parent_id=parent,
        item_type=kind,
        title=title,
        source_url=f"https://airtable.com/{base.id}/{table.id}/{record_id(record)}",
        content_hash=content_hash,
        # Airtable does not say when a record was changed, only when it was made.
        updated_at=timestamp(record.get("createdTime")),
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.restricted,
        metadata={"base_id": base.id, "table_id": table.id},
        access=base.access,
    )


def item_id_of(base: Base, table: Table, record: Mapping[str, Any]) -> str:
    return f"record:{base.id}:{table.id}:{record_id(record)}"


def comment_count(record: Mapping[str, Any]) -> int:
    count = record.get("commentCount")
    return count if isinstance(count, int) else 0


def record_item(
    scope: Scope, base: Base, table: Table, record: Mapping[str, Any], content: Content
) -> NormalizedExternalItem:
    # Reading the comments costs a call per record, so the hash only knows how many there are.
    comments = comment_count(record)
    said = f"\n{comments} comments" if comments else ""
    return _normalized(
        scope,
        base,
        table,
        record,
        kind=ExternalItemType.record,
        item_id=item_id_of(base, table, record),
        title=content.title,
        content_hash=hash_text(content.text() + said),
    )


def attachments(values: Iterable[Any]) -> dict[str, dict[str, Any]]:
    """Attachments in cell values, by id."""
    return {
        str(entry["id"]): entry
        for value in values
        if isinstance(value, list)
        for entry in value
        if isinstance(entry, dict) and re.fullmatch(FILE_PATTERN, str(entry.get("id")))
    }


def file_items(
    scope: Scope, settings: Settings, base: Base, table: Table, record: Mapping[str, Any]
) -> list[NormalizedExternalItem]:
    """The wanted files of a record, each once."""
    values = values_of(record)
    found = attachments(values.get(field_id) for field_id in table.file_fields)
    items = []
    for file_id, entry in sorted(found.items()):
        name, size = one_line(entry.get("filename"))[:1024], entry.get("size")
        mime = settings.mime_for(name)
        if mime is None or not isinstance(size, int) or not 0 < size <= settings.max_bytes:
            continue
        items.append(
            _normalized(
                scope,
                base,
                table,
                record,
                kind=ExternalItemType.attachment,
                item_id=f"file:{base.id}:{table.id}:{record_id(record)}:{file_id}",
                title=name,
                # The bytes behind an attachment id never change.
                content_hash=hash_text(f"airtable file {file_id} {size}"),
                parent=item_id_of(base, table, record),
                mime_type=mime,
            )
        )
    return items
