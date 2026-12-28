"""Trello JSON to items and text. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.trello.config import Settings, is_id
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType

MAX_TITLE = 1024


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


def card_item_id(card_id: str) -> str:
    return f"card:{card_id}"


def attachment_item_id(card_id: str, attachment_id: str) -> str:
    return f"attachment:{card_id}:{attachment_id}"


def parts(value: object) -> list[dict[str, Any]]:
    """The objects of a list; anything else of a sparse answer is nothing."""
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def text_of(value: object) -> str:
    return value if isinstance(value, str) else ""


def moment(value: object, object_id: str) -> datetime:
    """``value`` as a time, else the time the object was made, which its id begins with."""
    if isinstance(value, str):
        try:
            found = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            pass
        else:
            return found if found.tzinfo else found.replace(tzinfo=UTC)
    return datetime.fromtimestamp(int(object_id[:8], 16), tz=UTC)


def title_of(row: Mapping[str, Any], fallback: str) -> str:
    return text_of(row.get("name")).strip()[:MAX_TITLE] or fallback


def _order(row: Mapping[str, Any]) -> tuple[float, str]:
    position = row.get("pos")
    return (float(position) if isinstance(position, int | float) else 0.0, str(row.get("id")))


def _checklists(card: Mapping[str, Any]) -> str:
    blocks = []
    for checklist in sorted(parts(card.get("checklists")), key=_order):
        lines = [f"Checklist: {title_of(checklist, 'Checklist')}"]
        for entry in sorted(parts(checklist.get("checkItems")), key=_order):
            mark = "x" if entry.get("state") == "complete" else " "
            lines.append(f"- [{mark}] {text_of(entry.get('name'))}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def _comments(actions: Sequence[Mapping[str, Any]]) -> list[Entry]:
    entries = []
    for action in sorted(actions, key=lambda row: str(row.get("id"))):
        data, author = action.get("data"), action.get("memberCreator")
        if not isinstance(data, Mapping) or not is_id(action.get("id")):
            continue
        name = text_of(author.get("fullName")) if isinstance(author, Mapping) else ""
        entries.append(
            Entry(
                author=name or "Somebody",
                text=text_of(data.get("text")),
                created_at=moment(action.get("date"), str(action["id"])),
            )
        )
    return entries


def card_text(
    card: Mapping[str, Any],
    board_name: str,
    list_name: str,
    comments: Sequence[Mapping[str, Any]],
) -> str:
    labels = sorted(text_of(label.get("name")) for label in parts(card.get("labels")))
    body = [text_of(card.get("desc")).strip(), _checklists(card)]
    return render_document(
        title_of(card, "Card"),
        fields={
            "Board": board_name,
            "List": list_name,
            "Labels": ", ".join(label for label in labels if label),
            "Due": text_of(card.get("due")),
        },
        body="\n\n".join(block for block in body if block),
        entries=_comments(comments),
    )


def _web_address(card: Mapping[str, Any]) -> str:
    url = text_of(card.get("url"))
    if url.startswith("https://trello.com/") and len(url) <= 2048:
        return url
    return f"https://trello.com/c/{card['id']}"


def card_record(
    scope: Scope, card: Mapping[str, Any], board_id: str, text: str, access: ItemAccess
) -> NormalizedExternalItem:
    return _normalized(
        scope,
        access,
        kind=ExternalItemType.record,
        item_id=card_item_id(card["id"]),
        title=title_of(card, "Card"),
        url=_web_address(card),
        content_hash=hash_text(text),
        updated_at=moment(card.get("dateLastActivity"), card["id"]),
        metadata={"board_id": board_id},
    )


def wanted_file(settings: Settings, attachment: Mapping[str, Any]) -> tuple[str, str, int] | None:
    """(file name, MIME type, size) of an uploaded file that is synced."""
    if attachment.get("isUpload") is not True or not is_id(attachment.get("id")):
        return None
    name = text_of(attachment.get("fileName")) or text_of(attachment.get("name"))
    mime, size = settings.mime_for(name), attachment.get("bytes")
    if mime is None or not isinstance(size, int) or not 0 < size <= settings.max_bytes:
        return None
    return name, mime, size


def attachment_records(
    scope: Scope,
    settings: Settings,
    card: Mapping[str, Any],
    board_id: str,
    access: ItemAccess,
) -> list[NormalizedExternalItem]:
    if not settings.include_attachments:
        return []
    found = []
    for attachment in sorted(parts(card.get("attachments")), key=_order):
        wanted = wanted_file(settings, attachment)
        if wanted is None:
            continue
        name, mime, size = wanted
        # An upload never changes; another file is another attachment.
        digest = hash_dict({"id": attachment["id"], "name": name, "bytes": size})
        found.append(
            _normalized(
                scope,
                access,
                kind=ExternalItemType.attachment,
                item_id=attachment_item_id(card["id"], attachment["id"]),
                title=title_of(attachment, name[:MAX_TITLE]),
                url=_web_address(card),
                content_hash=digest,
                updated_at=moment(attachment.get("date"), attachment["id"]),
                metadata={"board_id": board_id},
                parent=card_item_id(card["id"]),
                mime_type=mime,
            )
        )
    return found


def _normalized(
    scope: Scope,
    access: ItemAccess,
    *,
    kind: ExternalItemType,
    item_id: str,
    title: str,
    url: str,
    content_hash: str,
    updated_at: datetime,
    metadata: dict[str, Any],
    parent: str | None = None,
    mime_type: str = "text/plain",
) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key="trello",
        provider_item_id=item_id,
        item_type=kind,
        title=title,
        source_url=url,
        content_hash=content_hash,
        updated_at=updated_at,
        sync_version=1,
        provider_parent_id=parent,
        mime_type=mime_type,
        metadata=metadata,
        access=access,
    )
