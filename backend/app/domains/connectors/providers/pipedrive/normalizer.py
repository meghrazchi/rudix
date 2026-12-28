"""Pipedrive rows to item texts and items. Pure functions."""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.models.enums import ExternalItemType

KINDS = {"deals": "deal", "organizations": "organization", "leads": "lead"}
_PATHS = {"deal": "deal", "organization": "organization", "lead": "leads/inbox"}
FILE_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "csv": "text/csv",
}
_LEAD_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_BLOCKS = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"})


def record_id(kind: str, value: Any) -> str | None:
    """A well-formed id of a record, safe to put into a path."""
    text = str(value) if isinstance(value, str | int) and not isinstance(value, bool) else ""
    if kind == "lead":
        return text if _LEAD_ID.fullmatch(text) else None
    return text if text.isascii() and text.isdigit() else None


def parse_time(value: Any) -> datetime:
    """``2025-01-01T10:20:00Z`` or ``2025-01-01 10:20:00``, both UTC; the epoch when absent."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


class _Text(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def html_to_text(value: Any) -> str:
    parser = _Text()
    parser.feed(str(value or ""))
    parser.close()
    lines = [line.strip() for line in "".join(parser.parts).replace("\xa0", " ").split("\n")]
    return "\n".join(line for line in lines if line)


def money(amount: Any, currency: Any) -> str | None:
    if isinstance(amount, bool) or not isinstance(amount, int | float):
        return None
    if abs(amount) >= 1e15:
        return str(amount)
    # Every digit counts: ``:g`` would round 1234567 to 1.23457e+06.
    digits = f"{amount:.4f}".rstrip("0").rstrip(".")
    return f"{digits} {currency or ''}".strip()


def title_of(kind: str, row: Mapping[str, Any], key: str) -> str:
    name = " ".join(str(row.get("name" if kind == "organization" else "title") or "").split())
    return name[:1024] or f"{kind.capitalize()} {key}"


def record_item(
    kind: str,
    row: Mapping[str, Any],
    text: str,
    access: ItemAccess,
    *,
    origin: str,
    organization_id: UUID,
    connection_id: UUID,
    external_source_id: UUID | None,
) -> NormalizedExternalItem:
    key = str(row["id"])
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        external_source_id=external_source_id,
        provider_key="pipedrive",
        provider_item_id=f"{kind}:{key}",
        item_type=ExternalItemType.record,
        title=title_of(kind, row, key),
        source_url=f"{origin}/{_PATHS[kind]}/{key}",
        content_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        updated_at=parse_time(row.get("update_time")),
        sync_version=1,
        mime_type="text/plain",
        access=access,
    )


def file_mime(row: Mapping[str, Any]) -> str | None:
    stem, dot, extension = str(row.get("file_name") or "").rpartition(".")
    return FILE_TYPES.get(extension.lower()) if stem and dot else None


def file_name(row: Mapping[str, Any]) -> str:
    name = str(row.get("file_name") or "").replace("\\", "/").rsplit("/", 1)[-1]
    return name[-255:] or f"file-{row.get('id')}"


def file_item(
    row: Mapping[str, Any],
    parent: tuple[str, str],
    access: ItemAccess,
    *,
    origin: str,
    organization_id: UUID,
    connection_id: UUID,
    external_source_id: UUID | None,
) -> NormalizedExternalItem:
    kind, parent_id = parent
    # A file's bytes are never replaced; renaming it does not change them.
    material = json.dumps(
        [row["id"], row.get("file_name"), row.get("file_size"), row.get("add_time")]
    )
    title = " ".join(str(row.get("name") or file_name(row)).split())[:1024]
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        external_source_id=external_source_id,
        provider_key="pipedrive",
        provider_item_id=f"file:{row['id']}",
        provider_parent_id=f"{kind}:{parent_id}",
        item_type=ExternalItemType.attachment,
        title=title or f"File {row['id']}",
        source_url=f"{origin}/{_PATHS[kind]}/{parent_id}",
        content_hash=hashlib.sha256(material.encode("utf-8")).hexdigest(),
        updated_at=parse_time(row.get("update_time")),
        sync_version=1,
        mime_type=file_mime(row),
        access=access,
    )
