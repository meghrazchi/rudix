"""Productboard JSON to documents. Pure functions.

Owners, creators, followers, customers, and author names are left out: they are personal data
and not needed to answer questions about the product. The API does not say who may see an item,
so the access of every item is unknown.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import unescape
from app.domains.connectors.sdk.transcript import render_document
from app.models.enums import ExternalItemType

MAX_TEXT_CHARS = 1_000_000
HOME_URL = "https://app.productboard.com/"
_LABELS = {"keyResult": "key result", "releaseGroup": "release group"}
# Neither class holds "<", so a text full of them is still read once.
_BREAK = re.compile(r"<(?:/(?:p|h[1-6]|li|tr|pre|blockquote|div)|br|hr)\b[^<>]*>", re.IGNORECASE)
_CELL = re.compile(r"</t[dh]\b[^<>]*>", re.IGNORECASE)
_TAG = re.compile(r"</?[a-zA-Z!][^<>]*>")
# Fields that have their own line, or are not text about the item.
_OWN = {"name", "description", "status", "archived", "owner", "tags", "teams", "content"}


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    connection_id: UUID


@dataclass(frozen=True)
class Document:
    item: NormalizedExternalItem
    text: str


def storable(text: str) -> str:
    """Without zero characters and half emoji, which no database or file takes."""
    return text.replace("\x00", "").encode("utf-8", "replace").decode()


def plain(value: Any) -> str:
    """Rich text as plain text."""
    if not isinstance(value, str):
        return ""
    text = _TAG.sub("", _CELL.sub(" ", _BREAK.sub("\n", value[:MAX_TEXT_CHARS])))
    lines = (" ".join(line.split()) for line in storable(unescape(text)).split("\n"))
    return "\n".join(line for line in lines if line)


def fields_of(row: Mapping[str, Any]) -> Mapping[str, Any]:
    fields = row.get("fields")
    return fields if isinstance(fields, dict) else {}


def name_of(row: Mapping[str, Any]) -> str:
    return " ".join(plain_name(fields_of(row).get("name")).split())


def plain_name(value: Any) -> str:
    return storable(value) if isinstance(value, str) and value != "[redacted]" else ""


def relationships(row: Mapping[str, Any]) -> tuple[list[dict[str, Any]], bool]:
    """The relationships named with a row, and whether there are more than these."""
    found = row.get("relationships")
    more = False
    if isinstance(found, dict):
        links = found.get("links")
        more = bool(links.get("next")) if isinstance(links, dict) else False
        found = found.get("data")
    rows = [entry for entry in found if isinstance(entry, dict)] if isinstance(found, list) else []
    return rows, more


def parent_in(entries: Sequence[Mapping[str, Any]]) -> str | None:
    for entry in entries:
        target = entry.get("target")
        if entry.get("type") == "parent" and isinstance(target, dict):
            return str(target.get("id") or "") or None
    return None


def _value(value: Any) -> str:
    """A custom field as text. People (anything with an address) are left out."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, str):
        return "" if value == "[redacted]" else plain(value)
    if isinstance(value, list):
        return ", ".join(sorted(part for entry in value if (part := _value(entry))))
    if isinstance(value, dict) and "email" not in value:
        if "name" in value:
            return plain_name(value["name"])
        if "value" in value:
            return _value(value["value"])
    return ""


def _measured(fields: Mapping[str, Any]) -> str:
    """The numbers of a key result. They are known by their shape: the API names no field."""
    for _, value in sorted(fields.items()):
        if isinstance(value, dict) and "currentValue" in value:
            start, now, target = (
                _value(value.get(f"{name}Value")) for name in ("start", "current", "target")
            )
            return f"{now or 'unknown'} (start {start or 'unknown'}, target {target or 'unknown'})"
    return ""


def _timeframe(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    start, end = value.get("startDate"), value.get("endDate")
    return f"{start or ''} to {end or ''}".strip() if start or end else ""


def _moment(value: Any) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _url(row: Mapping[str, Any]) -> str:
    links = row.get("links")
    address = str(links.get("html") or "") if isinstance(links, dict) else ""
    try:
        parts = urlsplit(address)
    except ValueError:
        return HOME_URL
    host = parts.hostname or ""
    good = (
        parts.scheme == "https" and host.endswith(".productboard.com") and "@" not in parts.netloc
    )
    return address if good and len(address) <= 2048 else HOME_URL


def _document(
    scope: Scope, row: Mapping[str, Any], item_id: str, kind: str, title: str, text: str
) -> Document:
    fields = fields_of(row)
    digest = hash_text(text)
    item = NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        provider_key="productboard",
        provider_item_id=item_id,
        item_type=ExternalItemType.record,
        title=title[:1024],
        source_url=_url(row),
        content_hash=digest,
        updated_at=_moment(
            row.get("updatedAt")
            or fields.get("updatedAt")
            or row.get("createdAt")
            or fields.get("createdAt")
        ),
        sync_version=1,
        mime_type="text/plain",
        metadata={"kind": kind, "text_hash": digest},
        access=ItemAccess.unknown(),
    )
    return Document(item, text)


def entity_document(
    scope: Scope,
    row: Mapping[str, Any],
    *,
    kind: str,
    path: Sequence[str],
    custom: Mapping[str, str],
) -> Document:
    fields = fields_of(row)
    label = _LABELS.get(kind, kind)
    title = name_of(row) or f"Untitled {label}"
    health = fields.get("health")
    progress = fields.get("workProgress")
    lines: dict[str, str] = {
        "Type": label.capitalize(),
        "Path": " / ".join(path),
        "Status": _value(fields.get("status")),
        "Health": plain_name(health.get("status")) if isinstance(health, dict) else "",
        "Progress": _value(progress),
        "Measured": _measured(fields),
        "Timeframe": _timeframe(fields.get("timeframe")),
        "Teams": _value(fields.get("teams")),
        "Tags": _value(fields.get("tags")),
        "Archived": "yes" if fields.get("archived") is True else "",
    }
    for field_id, name in sorted(custom.items(), key=lambda entry: (entry[1], entry[0])):
        if field_id not in _OWN and (text := _value(fields.get(field_id))):
            lines[name if name not in lines else f"{name} ({field_id})"] = text
    body = plain(fields.get("description"))
    text = render_document(title, fields=lines, body=body)[:MAX_TEXT_CHARS]
    return _document(scope, row, f"entity:{row['id']}", kind, title, text)


def _conversation(value: Any) -> str:
    if not isinstance(value, list):
        return plain(value)
    parts = []
    for part in value:
        if isinstance(part, dict) and (said := plain(part.get("content"))):
            who = "Customer" if part.get("authorType") == "customer" else "Agent"
            parts.append(f"{who}: {said}")
    return "\n\n".join(parts)


def note_document(scope: Scope, row: Mapping[str, Any]) -> Document:
    fields = fields_of(row)
    title = name_of(row) or "Untitled note"
    lines = {"Type": "Customer feedback note", "Tags": _value(fields.get("tags"))}
    body = _conversation(fields.get("content"))
    text = render_document(title, fields=lines, body=body)[:MAX_TEXT_CHARS]
    return _document(scope, row, f"note:{row['id']}", "note", title, text)
