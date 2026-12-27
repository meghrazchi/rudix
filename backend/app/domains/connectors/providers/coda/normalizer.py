"""Coda pages and rows to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.providers.coda.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.domains.connectors.sdk.transcript import render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_LINK_HOSTS = frozenset({"coda.io", "docs.superhuman.com"})
_PREFIX = {
    "h1": "# ",
    "h2": "## ",
    "h3": "### ",
    "h4": "#### ",
    "bulletedList": "- ",
    "numberedList": "1. ",
    "checkboxList": "- ",
    "collapsibleList": "- ",
    "blockQuote": "> ",
    "pullQuote": "> ",
}


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class Doc:
    id: str
    name: str
    updated_at: str
    access: ItemAccess


@dataclass(frozen=True)
class Column:
    id: str
    name: str


def one_line(value: object) -> str:
    return " ".join(str(value or "").split())


def timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def link(value: object, doc_id: str) -> str:
    """The address Coda names, when it is one of Coda's."""
    url = str(value or "")
    try:
        parts = urlsplit(url)
        fits = parts.scheme == "https" and parts.netloc in _LINK_HOSTS and len(url) <= 2048
    except ValueError:
        fits = False
    return url if fits else f"https://coda.io/d/_d{doc_id}"


def _cut(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def page_text(
    doc_name: str, page: Mapping[str, Any], lines: Sequence[Mapping[str, Any]]
) -> tuple[str, str]:
    """(title, text) of a page from its lines."""
    title = one_line(page.get("name"))[:1024] or "Untitled page"
    body = []
    for line in lines:
        content = line.get("itemContent")
        if not isinstance(content, Mapping):
            continue
        level = content.get("lineLevel")
        indent = "  " * min(level, 8) if isinstance(level, int) and level > 0 else ""
        text = str(content.get("content") or "")
        body.append(f"{indent}{_PREFIX.get(str(content.get('style')), '')}{text}")
    fields = {"Doc": doc_name, "Subtitle": one_line(page.get("subtitle"))}
    return title, _cut(render_document(title, fields=fields, body="\n".join(body)))


def is_enough_text(lines: Sequence[Mapping[str, Any]]) -> bool:
    """More than a document holds, so what comes after these lines would be cut off."""
    size = 0
    for line in lines:
        content = line.get("itemContent")
        size += len(str(content.get("content") or "")) if isinstance(content, Mapping) else 0
    return size > MAX_TEXT_CHARS


def read_columns(entries: Sequence[Mapping[str, Any]]) -> tuple[Column, ...]:
    """The columns with values; buttons hold none."""
    found = []
    for entry in entries:
        form = entry.get("format")
        if isinstance(form, Mapping) and form.get("type") == "button":
            continue
        found.append(Column(str(entry.get("id")), one_line(entry.get("name"))))
    return tuple(found)


def _cell(value: Any) -> str:
    if value is None or value == "":
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(text for entry in value if (text := _cell(entry)))
    return str(value).strip()


def row_text(
    doc_name: str, table_name: str, columns: Sequence[Column], row: Mapping[str, Any]
) -> tuple[str, str] | None:
    """(title, text) of a row; None for a row without values."""
    values = row.get("values")
    if not isinstance(values, Mapping):
        return None
    filled = [(c.name, text) for c in columns if (text := _cell(values.get(c.id)))]
    if not filled:
        return None
    title = one_line(row.get("name"))[:1024] or "Row"
    fields = {"Doc": doc_name, "Table": table_name}
    for name, text in filled:
        fields[f"{name} (column)" if name in fields else name] = text
    return title, _cut(render_document(title, fields=fields))


def _item(
    scope: Scope,
    doc: Doc,
    *,
    kind: ExternalItemType,
    item_id: str,
    title: str,
    url: str,
    content_hash: str,
    updated: object,
    parent: str | None = None,
    version: str | None = None,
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
        source_url=url,
        content_hash=content_hash,
        updated_at=timestamp(updated),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        metadata={"doc_id": doc.id, **({"version": version} if version else {})},
        access=doc.access,
    )


def page_item(scope: Scope, doc: Doc, page: Mapping[str, Any]) -> NormalizedExternalItem:
    """The lines are read only when the page changed, so the hash is made of its times."""
    updated = page.get("updatedAt") or doc.updated_at
    parent = page.get("parent")
    said = [doc.name, page.get("name"), page.get("subtitle"), updated]
    return _item(
        scope,
        doc,
        kind=ExternalItemType.wiki_page,
        item_id=f"page:{doc.id}:{page.get('id')}",
        title=one_line(page.get("name"))[:1024] or "Untitled page",
        url=link(page.get("browserLink"), doc.id),
        content_hash=hash_dict(said),
        updated=updated,
        parent=f"page:{doc.id}:{parent.get('id')}" if isinstance(parent, Mapping) else None,
    )


def row_item(
    scope: Scope,
    doc: Doc,
    table_id: str,
    row: Mapping[str, Any],
    title: str,
    text: str,
) -> NormalizedExternalItem:
    return _item(
        scope,
        doc,
        kind=ExternalItemType.record,
        item_id=f"row:{doc.id}:{table_id}:{row.get('id')}",
        title=title,
        url=link(row.get("browserLink"), doc.id),
        content_hash=hash_text(text),
        version=hash_text(text),
        updated=row.get("updatedAt"),
    )
