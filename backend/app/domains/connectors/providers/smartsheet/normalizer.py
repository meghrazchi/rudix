"""Smartsheet rows, comments, and files to text and items. Pure functions.

Rows are grouped so that a hash stays the same when the sheet is sorted or rows move: rows are
ordered by their id, a row and everything indented under it stay together, and a group ends
after a row whose id says so. A new or deleted row then changes one group only. Row numbers
are never part of the text.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType

PROVIDER = "smartsheet"
# One group in eight row families ends a group, on average; the others are safety limits.
_BOUNDARY = 8
MAX_ROWS = 40
MAX_CHARS = 12_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

Row = Mapping[str, Any]


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


@dataclass(frozen=True)
class Sheet:
    id: str
    name: str
    url: str
    modified_at: datetime
    access: ItemAccess
    columns: tuple[tuple[int, str], ...]
    primary: int | None


def moment(value: Any) -> datetime:
    """An ISO 8601 time of Smartsheet; the start of 1970 when there is none."""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def columns_of(raw: Any) -> tuple[tuple[tuple[int, str], ...], int | None]:
    """(id, title) of every column and the id of the primary one."""
    listed = [c for c in raw or [] if isinstance(c, dict) and isinstance(c.get("id"), int)]
    columns = tuple((c["id"], str(c.get("title") or "Column")) for c in listed)
    primary = next((c["id"] for c in listed if c.get("primary") is True), None)
    return columns, primary if primary is not None else (columns[0][0] if columns else None)


def cell_text(cell: Mapping[str, Any]) -> str:
    """What the sheet shows, with the address of a link. Formulas give their result."""
    value = cell.get("displayValue")
    if value is None:
        value = cell.get("value")
    if isinstance(value, bool):
        value = "Yes" if value else "No"
    text = "" if value is None else str(value).strip()
    link = cell.get("hyperlink")
    address = str(link.get("url") or "") if isinstance(link, dict) else ""
    if address.startswith(("https://", "http://")) and address != text:
        text = f"{text} <{address}>".strip()
    return text


def cells_of(row: Row) -> dict[int, str]:
    return {
        cell["columnId"]: text
        for cell in row.get("cells") or []
        if isinstance(cell, dict) and isinstance(cell.get("columnId"), int)
        if (text := cell_text(cell))
    }


def comment_entries(discussions: Sequence[Mapping[str, Any]]) -> list[Entry]:
    found = []
    for discussion in discussions:
        for comment in discussion.get("comments") or []:
            if not isinstance(comment, dict):
                continue
            author = comment.get("createdBy")
            author = author if isinstance(author, dict) else {}
            found.append(
                Entry(
                    author=str(author.get("name") or "Someone"),
                    text=str(comment.get("text") or ""),
                    created_at=moment(comment.get("createdAt")),
                )
            )
    return found


def _comment_lines(entries: Sequence[Entry]) -> list[str]:
    lines = []
    for entry in sorted(entries, key=lambda e: (e.created_at, e.author, e.text)):
        if text := entry.text.strip():
            when = entry.created_at.astimezone(UTC).strftime("%Y-%m-%d %H:%M UTC")
            lines.append(f"{entry.author.strip()} ({when}):\n{text}")
    return lines


def primary_text(sheet: Sheet, row: Row) -> str:
    cells = cells_of(row)
    if sheet.primary is not None and sheet.primary in cells:
        return cells[sheet.primary]
    return next((cells[column] for column, _ in sheet.columns if column in cells), "(untitled)")


def row_block(sheet: Sheet, row: Row, parent: Row | None, comments: Sequence[Entry]) -> str:
    """One row with its column names; empty for a row with nothing in it."""
    cells = cells_of(row)
    if not cells and not comments:
        return ""
    lines = [f"Row: {primary_text(sheet, row)}"]
    if parent is not None:
        lines.append(f"Under: {primary_text(sheet, parent)}")
    lines += [
        f"{title}: {cells[column]}"
        for column, title in sheet.columns
        if column != sheet.primary and column in cells
    ]
    return "\n".join([*lines, *_comment_lines(comments)])


def _ends_group(row_id: int) -> bool:
    return hashlib.sha256(str(row_id).encode()).digest()[0] % _BOUNDARY == 0


def families(rows: Sequence[Row]) -> list[list[Row]]:
    """Each top-level row with all rows indented under it, both ordered by row id."""
    by_id = {row["id"]: row for row in rows}
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        top, seen = row, {row["id"]}
        while (parent := by_id.get(top.get("parentId") or 0)) and parent["id"] not in seen:
            top = parent
            seen.add(top["id"])
        grouped.setdefault(top["id"], []).append(row)
    return [
        sorted(grouped[top], key=lambda row: (row["id"] != top, row["id"]))
        for top in sorted(grouped)
    ]


def group_rows(
    sheet: Sheet, rows: Sequence[Row], comments: Mapping[int, Sequence[Entry]]
) -> list[list[tuple[Row, str]]]:
    """Groups of (row, text block) with stable borders."""
    by_id = {row["id"]: row for row in rows}
    groups: list[list[tuple[Row, str]]] = []
    group: list[tuple[Row, str]] = []
    size = 0
    for family in families(rows):
        for row in family:
            parent = by_id.get(row.get("parentId") or 0)
            block = row_block(sheet, row, parent, comments.get(row["id"], ()))
            if not block:
                continue
            if group and (len(group) >= MAX_ROWS or size + len(block) > MAX_CHARS):
                groups.append(group)
                group, size = [], 0
            group.append((row, block))
            size += len(block)
        if group and _ends_group(family[0]["id"]):
            groups.append(group)
            group, size = [], 0
    return [*groups, group] if group else groups


def _item(
    scope: Scope,
    sheet: Sheet,
    *,
    item_id: str,
    item_type: ExternalItemType,
    title: str,
    content_hash: str,
    url: str,
    updated_at: datetime,
    mime_type: str,
    parent: str | None,
) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER,
        provider_item_id=item_id,
        item_type=item_type,
        title=title[:1024],
        source_url=url[:2048],
        content_hash=content_hash,
        updated_at=updated_at,
        sync_version=1,
        mime_type=mime_type,
        provider_parent_id=parent,
        acl_hash=sheet.access.digest(),
        access=sheet.access,
        metadata={"sheet_id": sheet.id},
    )


def sheet_item(
    scope: Scope, sheet: Sheet, comments: Sequence[Entry]
) -> tuple[NormalizedExternalItem, str]:
    """The sheet itself: its columns and the discussions about the whole sheet."""
    text = render_document(
        sheet.name,
        fields={"Columns": ", ".join(title for _, title in sheet.columns)},
        body="\n\n".join(_comment_lines(comments)),
    )
    item = _item(
        scope,
        sheet,
        item_id=f"sheet:{sheet.id}",
        item_type=ExternalItemType.record,
        title=sheet.name,
        content_hash=hash_text(text),
        url=sheet.url,
        updated_at=sheet.modified_at,
        mime_type="text/plain",
        parent=None,
    )
    return item, text


def group_item(
    scope: Scope, sheet: Sheet, group: Sequence[tuple[Row, str]]
) -> tuple[NormalizedExternalItem, str]:
    first = group[0][0]
    title = f"{sheet.name}: {primary_text(sheet, first)}"
    text = render_document(sheet.name, body="\n\n".join(block for _, block in group))
    changed = max(moment(row.get("modifiedAt")) for row, _ in group)
    item = _item(
        scope,
        sheet,
        item_id=f"rows:{sheet.id}:{first['id']}",
        item_type=ExternalItemType.record,
        title=title,
        content_hash=hash_text(text),
        url=f"{sheet.url}{'&' if '?' in sheet.url else '?'}rowId={first['id']}",
        updated_at=changed if changed > _EPOCH else sheet.modified_at,
        mime_type="text/plain",
        parent=f"sheet:{sheet.id}",
    )
    return item, text


def file_item(
    scope: Scope, sheet: Sheet, attachment: Mapping[str, Any], name: str, mime: str
) -> NormalizedExternalItem:
    """A file. A new version has another id, time, or size."""
    facts = {name: attachment.get(name) for name in ("id", "createdAt", "sizeInKb")}
    return _item(
        scope,
        sheet,
        item_id=f"file:{sheet.id}:{attachment['id']}",
        item_type=ExternalItemType.attachment,
        title=name,
        content_hash=hash_dict(facts),
        url=sheet.url,
        updated_at=moment(attachment.get("createdAt")),
        mime_type=mime,
        parent=f"sheet:{sheet.id}",
    )
