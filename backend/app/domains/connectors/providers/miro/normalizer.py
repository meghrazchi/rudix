"""Miro JSON to text and ``NormalizedExternalItem``. Pure functions.

The text is grouped by frame and read top to bottom, then left to right. The content hash
covers which texts are in which frame, not where they are, so moving things around does not
embed a board again.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
_MAX_TITLE = 1000
# Things whose tops are this close stand in one row.
_ROW = 50.0
_TEXT_TYPES = frozenset({"sticky_note", "text", "shape", "card", "app_card"})
_BLOCKS = frozenset("blockquote br div h1 h2 h3 h4 h5 h6 hr li ol p pre table tr ul".split())
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class SyncScope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class Section:
    """One frame, or what lies outside every frame (no title)."""

    title: str | None
    texts: tuple[str, ...]


class _Text(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


def clean(value: object) -> str:
    """A name as typed: no signs that cannot be stored, and on one line."""
    text = str(value or "").encode("utf-8", "replace").decode().replace("\x00", "")
    return " ".join(text.split())


def plain(value: object) -> str:
    """The words of a Miro text, which may be HTML."""
    parser = _Text()
    parser.feed(str(value or ""))
    parser.close()
    text = "".join(parser.parts).encode("utf-8", "replace").decode().replace("\x00", "")
    text = re.sub(r"[^\S\n]+", " ", text)
    return re.sub(r" ?\n[ \n]*", "\n", text).strip()


def timestamp(value: object) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def _number(holder: object, name: str) -> float:
    value = holder.get(name) if isinstance(holder, dict) else None
    return float(value) if isinstance(value, int | float) and abs(value) < 1e12 else 0.0


def _reading_order(items: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """Rows from top to bottom, each from left to right. Positions are of the middle."""
    placed = []
    for item in items:
        position, geometry = item.get("position"), item.get("geometry")
        top = _number(position, "y") - _number(geometry, "height") / 2
        left = _number(position, "x") - _number(geometry, "width") / 2
        placed.append((top, left, str(item.get("id")), item))
    placed.sort(key=lambda entry: entry[:3])
    ordered: list[tuple[int, float, str, Mapping[str, Any]]] = []
    row, row_top = 0, float("-inf")
    for top, left, item_id, item in placed:
        if top - row_top > _ROW:
            row, row_top = row + 1, top
        ordered.append((row, left, item_id, item))
    return [entry[3] for entry in sorted(ordered, key=lambda entry: entry[:3])]


def _data(item: Mapping[str, Any]) -> dict[str, Any]:
    data = item.get("data")
    return data if isinstance(data, dict) else {}


def item_text(item: Mapping[str, Any]) -> str:
    kind, data = item.get("type"), _data(item)
    if kind not in _TEXT_TYPES:
        return ""
    if kind in ("card", "app_card"):
        fields = data.get("fields")
        values = [data.get("title"), data.get("description")]
        values += (
            [f.get("value") for f in fields if isinstance(f, dict)]
            if isinstance(fields, list)
            else []
        )
        return "\n".join(text for value in values if (text := plain(value)))
    return plain(data.get("content"))


def sections(items: list[dict[str, Any]]) -> list[Section]:
    frames = {str(item.get("id")): item for item in items if item.get("type") == "frame"}
    inside: dict[str, list[dict[str, Any]]] = {}
    for item in items:
        parent = item.get("parent")
        frame_id = str(parent.get("id")) if isinstance(parent, dict) else ""
        inside.setdefault(frame_id if frame_id in frames else "", []).append(item)
    found = []
    for frame in [*_reading_order(frames.values()), None]:
        children = inside.get(str(frame.get("id")) if frame else "", [])
        texts = tuple(text for item in _reading_order(children) if (text := item_text(item)))
        title = (clean(_data(frame).get("title")) or "Untitled frame") if frame else None
        # An empty frame still says something by its title.
        if texts or frame:
            found.append(Section(title, texts))
    return found


def _bullet(text: str) -> str:
    return "- " + text.replace("\n", "\n  ")


def board_name(board: Mapping[str, Any]) -> str:
    return clean(board.get("name"))[:_MAX_TITLE].strip() or "Miro board"


def board_document(board: Mapping[str, Any], found: list[Section], *, cut: bool) -> str:
    blocks = []
    for section in found:
        lines = [f"Frame: {section.title}" if section.title else "Outside of frames"]
        lines += [_bullet(text) for text in section.texts]
        blocks.append("\n".join(lines))
    body = "\n\n".join(blocks)
    if cut or len(body) > MAX_TEXT_CHARS:
        body = f"{body[:MAX_TEXT_CHARS]}\n\n(This board holds more than can be read.)"
    return render_document(
        board_name(board),
        fields={"Type": "Miro board", "Description": clean(board.get("description")) or None},
        body=body,
    )


def board_hash(board: Mapping[str, Any], found: list[Section], *, cut: bool) -> str:
    return hash_dict(
        {
            "name": board_name(board),
            "description": clean(board.get("description")),
            "sections": sorted([s.title or "", sorted(s.texts)] for s in found),
            "cut": cut,
        }
    )


def board_url(board: Mapping[str, Any]) -> str:
    link = str(board.get("viewLink") or "")
    if link.startswith("https://miro.com/") and urlsplit(link).netloc == "miro.com":
        return link[:2000]
    return f"https://miro.com/app/board/{board['id']}/"


def _item(
    scope: SyncScope,
    *,
    item_id: str,
    kind: ExternalItemType,
    title: str,
    url: str,
    content_hash: str,
    updated_at: datetime,
    access: ItemAccess,
    parent: str | None = None,
) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key="miro",
        provider_item_id=item_id,
        item_type=kind,
        title=title,
        source_url=url,
        content_hash=content_hash,
        updated_at=updated_at,
        sync_version=1,
        provider_parent_id=parent,
        mime_type="text/plain" if kind is ExternalItemType.wiki_page else None,
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
    )


def board_item(
    scope: SyncScope,
    board: Mapping[str, Any],
    found: list[Section] | None,
    access: ItemAccess,
    *,
    cut: bool,
) -> NormalizedExternalItem:
    """``found`` is None for a board whose content cannot be read now."""
    return _item(
        scope,
        item_id=f"board:{board['id']}",
        kind=ExternalItemType.wiki_page,
        title=board_name(board),
        url=board_url(board),
        content_hash=(
            hash_dict({"unreadable": True}) if found is None else board_hash(board, found, cut=cut)
        ),
        updated_at=timestamp(board.get("modifiedAt")),
        access=access,
    )


def file_title(item: Mapping[str, Any]) -> str:
    return clean(_data(item).get("title"))[:_MAX_TITLE].strip() or "Miro file"


def file_item(
    scope: SyncScope, board: Mapping[str, Any], item: Mapping[str, Any], access: ItemAccess
) -> NormalizedExternalItem:
    """Miro names no version or digest of a file, so its time of change stands for it."""
    item_id = str(item["id"])
    title = file_title(item)
    return _item(
        scope,
        item_id=f"file:{board['id']}:{item_id}",
        kind=ExternalItemType.attachment,
        title=title,
        url=f"{board_url(board).split('?')[0]}?moveToWidget={item_id}",
        content_hash=hash_dict({"file": item_id, "title": title, "at": item.get("modifiedAt")}),
        updated_at=timestamp(item.get("modifiedAt")),
        access=access,
        parent=f"board:{board['id']}",
    )
