"""monday.com answers to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.providers.monday.config import ID_PATTERN, Settings
from app.domains.connectors.providers.monday.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
UNKNOWN_AUTHOR = "Unknown author"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_HOME = "https://monday.com/"
# Left out of the text: they change by themselves, only hold addresses or ids, or (mirror,
# board_relation, dependency) show other boards, which may have other readers.
_SKIPPED_COLUMNS = frozenset(
    "auto_number board_relation button color_picker creation_log dependency doc file formula "
    "item_id last_updated mirror name progress subtasks time_tracking unsupported".split()
)
_PICTURE = re.compile(r"!\[([^\]]*)\]\([^)]*\)")


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


def number(value: object) -> str:
    """An id of monday.com. Without one a page is not complete, so nothing may be concluded."""
    text = str(value)
    if re.fullmatch(ID_PATTERN, text) is None:
        raise ConnectorProviderUnavailableError("monday.com left an id out of its answer.")
    return text


def rows(data: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    """A list the answer must have; entries monday.com could not read are None."""
    value = data.get(name)
    if not isinstance(value, list):
        raise ConnectorProviderUnavailableError(f"monday.com sent no list of {name}.")
    return [row for row in value if isinstance(row, dict)]


def optional_rows(data: Mapping[str, Any], name: str) -> list[dict[str, Any]]:
    value = data.get(name)
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def timestamp(value: object) -> datetime:
    """A time of monday.com; the epoch when it is absent, so texts stay the same."""
    try:
        parsed = datetime.fromisoformat(str(value).replace(" UTC", "+00:00"))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def title_of(entry: Mapping[str, Any], fallback: str) -> str:
    return str(entry.get("name") or "").strip()[:1024] or fallback


def _part(entry: Mapping[str, Any], outer: str, inner: str) -> str:
    value = entry.get(outer)
    return str(value.get(inner) or "").strip() if isinstance(value, dict) else ""


def _address(value: object) -> str:
    """A link into monday.com, or its start page when the answer has none."""
    url = str(value or "")
    try:
        parts = urlsplit(url)
    except ValueError:
        return _HOME
    host = parts.hostname or ""
    good = parts.scheme == "https" and (host == "monday.com" or host.endswith(".monday.com"))
    return url if good and len(url) <= 2048 else _HOME


def _columns(item: Mapping[str, Any]) -> dict[str, str]:
    """Column title to value, in an order that does not depend on the board's layout."""
    named = [
        (_part(value, "column", "title") or str(value.get("id")), str(value.get("id")), value)
        for value in optional_rows(item, "column_values")
        if value.get("type") not in _SKIPPED_COLUMNS
    ]
    found: dict[str, str] = {}
    for title, _, value in sorted(named, key=lambda entry: entry[:2]):
        if text := str(value.get("text") or "").strip():
            found[title] = f"{found[title]}; {text}" if title in found else text
    return found


def _subitems(item: Mapping[str, Any]) -> str:
    lines = []
    for sub in sorted(optional_rows(item, "subitems"), key=lambda s: str(s.get("id")).zfill(20)):
        values = "; ".join(f"{name}: {text}" for name, text in _columns(sub).items())
        lines.append(f"- {title_of(sub, 'Subitem')}" + (f" ({values})" if values else ""))
    return "\n".join(["Subitems:", *lines]) if lines else ""


def _entries(updates: Iterable[Mapping[str, Any]]) -> list[Entry]:
    spoken = [entry for update in updates for entry in (update, *optional_rows(update, "replies"))]
    spoken.sort(key=lambda entry: str(entry.get("id")).zfill(20))
    return [
        Entry(
            _part(entry, "creator", "name") or UNKNOWN_AUTHOR,
            str(entry.get("text_body") or ""),
            timestamp(entry.get("created_at")),
        )
        for entry in spoken
    ]


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def item_title(item: Mapping[str, Any]) -> str:
    return title_of(item, f"Item {item['id']}")


def item_text(item: Mapping[str, Any]) -> str:
    fields = {
        "Board": _part(item, "board", "name"),
        "Group": _part(item, "group", "title"),
    }
    for name, text in _columns(item).items():
        fields[f"{name} (column)" if name in fields else name] = text
    entries = _entries(optional_rows(item, "updates"))
    return _clip(
        render_document(item_title(item), fields=fields, body=_subitems(item), entries=entries)
    )


def doc_text(name: str, markdown: str) -> str:
    # Addresses of pictures are signed anew every time and say nothing.
    return _clip(render_document(name, body=_PICTURE.sub(r"\1", markdown)))


def doc_ids(item: Mapping[str, Any]) -> set[str]:
    """Object ids of the docs in the doc and file columns of an item."""
    found = set()
    for value in optional_rows(item, "column_values"):
        for entry in (value.get("file"), *optional_rows(value, "files")):
            if isinstance(entry, dict) and entry.get("object_id"):
                found.add(number(entry["object_id"]))
    return found


def _normalized(
    scope: Scope,
    access: ItemAccess,
    *,
    kind: ExternalItemType,
    item_id: str,
    title: str,
    url: object,
    content_hash: str,
    updated_at: object,
    parent: str | None = None,
    mime_type: str = "text/plain",
    metadata: dict[str, Any] | None = None,
) -> NormalizedExternalItem:
    public = access.mode is ItemAccessMode.public_in_source
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id,
        provider_parent_id=parent,
        item_type=kind,
        title=title,
        source_url=_address(url),
        content_hash=content_hash,
        updated_at=timestamp(updated_at),
        sync_version=1,
        mime_type=mime_type,
        visibility=ExternalItemVisibility.org_wide if public else ExternalItemVisibility.restricted,
        metadata=metadata or {},
        access=access,
    )


def item_record(
    scope: Scope, item: Mapping[str, Any], text: str, access: ItemAccess
) -> NormalizedExternalItem:
    return _normalized(
        scope,
        access,
        kind=ExternalItemType.record,
        item_id=f"item:{item['id']}",
        title=item_title(item),
        url=item.get("url"),
        content_hash=hash_text(text),
        updated_at=item.get("updated_at"),
        metadata={"board_id": _part(item, "board", "id")},
    )


def file_records(
    scope: Scope, settings: Settings, item: Mapping[str, Any], access: ItemAccess
) -> list[NormalizedExternalItem]:
    """The wanted files of an item, its comments, and their replies, each once."""
    updates = optional_rows(item, "updates")
    holders: Sequence[Mapping[str, Any]] = [
        item,
        *updates,
        *(reply for update in updates for reply in optional_rows(update, "replies")),
    ]
    assets = {number(a.get("id")): a for holder in holders for a in optional_rows(holder, "assets")}
    found = []
    for asset_id, asset in sorted(assets.items()):
        name = title_of(asset, "")
        mime, size = settings.mime_for(name), asset.get("file_size")
        if mime is None or not isinstance(size, int) or not 0 < size <= settings.max_bytes:
            continue
        found.append(
            _normalized(
                scope,
                access,
                kind=ExternalItemType.attachment,
                item_id=f"file:{asset_id}",
                title=name,
                url=asset.get("url"),
                # The bytes behind an asset id never change.
                content_hash=hash_text(f"monday file {asset_id} {size}"),
                updated_at=asset.get("created_at"),
                parent=f"item:{item['id']}",
                mime_type=mime,
            )
        )
    return found


def doc_record(scope: Scope, doc: Mapping[str, Any], access: ItemAccess) -> NormalizedExternalItem:
    object_id = number(doc.get("object_id"))
    title = title_of(doc, f"Doc {object_id}")
    return _normalized(
        scope,
        access,
        kind=ExternalItemType.wiki_page,
        item_id=f"doc:{object_id}",
        title=title,
        url=doc.get("url"),
        # The text costs a call per doc, so it is read only when its time of change is new.
        content_hash=hash_text(f"monday doc {object_id} {title} {doc.get('updated_at')}"),
        updated_at=doc.get("updated_at"),
    )
