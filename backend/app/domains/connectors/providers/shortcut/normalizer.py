"""Pure functions: Shortcut records to items and document text."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.shortcut.registration import PROVIDER_KEY
from app.domains.connectors.providers.shortcut.workspace import Workspace, uuid_of
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType

_APP = "https://app.shortcut.com/"
_TYPES = {
    "story": ExternalItemType.issue,
    "epic": ExternalItemType.record,
    "iteration": ExternalItemType.record,
    "objective": ExternalItemType.record,
    "doc": ExternalItemType.wiki_page,
}


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


@dataclass(frozen=True)
class ItemKey:
    """``story:<workspace>:12``: ids of two workspaces never meet."""

    kind: str
    workspace_id: str
    number: str

    def __str__(self) -> str:
        return f"{self.kind}:{self.workspace_id}:{self.number}"


def parse_key(provider_item_id: str) -> ItemKey | None:
    parts = provider_item_id.split(":")
    if len(parts) != 3 or parts[0] not in _TYPES or uuid_of(parts[1]) is None:
        return None
    return ItemKey(*parts) if record_id(parts[0], parts[2]) == parts[2] else None


def record_id(kind: str, value: object) -> str | None:
    """A Doc has a UUID, everything else a whole number."""
    if kind == "doc":
        return uuid_of(value)
    text = str(value) if isinstance(value, int | str) and not isinstance(value, bool) else ""
    return text if text.isascii() and text.isdigit() and len(text) <= 19 else None


def timestamp(value: object) -> datetime:
    try:
        found = datetime.fromisoformat(str(value))
    except ValueError:
        return datetime(1970, 1, 1, tzinfo=UTC)
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _record(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def nested(value: object) -> list[dict[str, Any]]:
    """The records of a nested list, which holds only its first page."""
    rows = _record(value).get("entities", value)
    return [row for row in rows if isinstance(row, dict)] if isinstance(rows, list) else []


def total(value: object) -> int:
    """How many a nested list has; one more than none when it does not say."""
    found = _record(value).get("total_items")
    return found if isinstance(found, int) else 1


def _names(value: object) -> str | None:
    return ", ".join(name for row in nested(value) if (name := _text(row.get("name")))) or None


def _name(value: object) -> str | None:
    return _text(_record(value).get("name")) or None


def _day(value: object) -> str | None:
    return _text(value)[:10] or None


def title_of(kind: str, row: dict[str, Any], number: str) -> str:
    raw = _text(row.get("title" if kind == "doc" else "name")).strip()
    fallback = "Untitled Doc" if kind == "doc" else f"{kind.capitalize()} {number}"
    return raw[:1024].strip() or fallback


def fields_of(kind: str, row: dict[str, Any]) -> dict[str, str | None]:
    """The ``Name: value`` lines of the document."""
    if kind == "story":
        return {
            "Story type": _text(row.get("story_type")) or None,
            "State": _name(row.get("workflow_state")),
            "Team": _name(row.get("team")),
            "Epic": _name(row.get("epic")),
            "Iteration": _names(row.get("iterations")),
            "Owners": _names(row.get("owners")),
            "Labels": _names(row.get("labels")),
            "Deadline": _day(row.get("deadline")),
        }
    if kind == "epic":
        return {
            "State": _name(row.get("epic_state")),
            "Teams": _names(row.get("teams")),
            "Objectives": _names(row.get("objectives")),
            "Owners": _names(row.get("owners")),
            "Labels": _names(row.get("labels")),
            "Deadline": _day(row.get("deadline")),
        }
    if kind == "iteration":
        return {
            "Start": _day(row.get("start_date")),
            "End": _day(row.get("end_date")),
            "Teams": _names(row.get("teams")),
            "Labels": _names(row.get("labels")),
        }
    if kind == "objective":
        return {
            "State": _text(row.get("state")) or None,
            "Teams": _names(row.get("teams")),
            "Owners": _names(row.get("owners")),
            "Categories": _names(row.get("categories")),
            "Key results": _names(row.get("key_results")),
        }
    return {}


def body_of(kind: str, row: dict[str, Any], checklist: Iterable[dict[str, Any]] = ()) -> str:
    text = _text(row.get("content_markdown" if kind == "doc" else "description"))
    tasks = [
        f"- [{'x' if task.get('completed') is True else ' '}] {description}"
        for task in checklist
        if (description := _text(task.get("description")))
    ]
    return "\n".join([text, "", "Checklist:", *tasks]) if tasks else text


def entries(comments: Iterable[dict[str, Any]]) -> list[Entry]:
    return [
        Entry(
            author=_name(comment.get("author")) or "Unknown",
            text=_text(comment.get("text")),
            created_at=timestamp(comment.get("created_at")),
        )
        for comment in comments
        if comment.get("deleted") is not True
    ]


def document(
    kind: str,
    row: dict[str, Any],
    number: str,
    *,
    checklist: Iterable[dict[str, Any]] = (),
    comments: Iterable[dict[str, Any]] = (),
) -> str:
    return render_document(
        title_of(kind, row, number),
        fields=fields_of(kind, row),
        body=body_of(kind, row, checklist),
        entries=entries(comments),
    )


def to_item(
    kind: str, row: dict[str, Any], workspace: Workspace, scope: Scope
) -> NormalizedExternalItem | None:
    """A row of a list; None when it does not name its record."""
    number = record_id(kind, row.get("id"))
    if number is None:
        return None
    updated = timestamp(row.get("updated_at") or row.get("created_at"))
    # What of the text the list shows, so that a change shows even without a new time.
    seen = [
        title_of(kind, row, number),
        fields_of(kind, row),
        body_of(kind, row),
        [
            (part.get("id"), part.get("text"), part.get("description"), part.get("deleted"))
            for name in ("comments", "checklist_items")
            for part in nested(row.get(name))
        ],
        [_record(row.get(name)).get("total_items") for name in ("comments", "checklist_items")],
    ]
    url = _text(row.get("app_url"))
    if not url.startswith(_APP) or len(url) > 2048:
        page = "write" if kind == "doc" else f"{kind}/{number}"
        url = f"{_APP}{workspace.slug}/{page}"
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=str(ItemKey(kind, workspace.id, number)),
        item_type=_TYPES[kind],
        title=title_of(kind, row, number),
        source_url=url,
        content_hash=hash_dict([kind, workspace.id, number, updated.isoformat(), seen]),
        updated_at=updated,
        sync_version=1,
        mime_type="text/plain",
        # Shortcut does not say who may read a Doc: it can be private or shared with a few.
        access=ItemAccess.unknown() if kind == "doc" else workspace.access(),
    )
