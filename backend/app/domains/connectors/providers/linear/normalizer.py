"""Linear objects to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.linear.access import item_access
from app.domains.connectors.providers.linear.registration import PROVIDER_KEY
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
UNKNOWN_AUTHOR = "Unknown author"
ITEM_TYPES = {
    "issue": ExternalItemType.issue,
    "project": ExternalItemType.record,
    "document": ExternalItemType.wiki_page,
}
_HEALTH = {"onTrack": "on track", "atRisk": "at risk", "offTrack": "off track"}

Node = Mapping[str, Any]


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class Document:
    """An item with its text."""

    item: NormalizedExternalItem
    text: str


def timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ConnectorProviderUnavailableError("Linear sent an item without its time") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _name(value: object) -> str | None:
    return str(value.get("name") or "").strip() or None if isinstance(value, Mapping) else None


def _title(kind: str, node: Node) -> str:
    if kind == "issue":
        title = f"{node.get('identifier') or ''} {node.get('title') or ''}"
    else:
        title = str(node.get("name" if kind == "project" else "title") or "")
    return title.strip()[:1024].strip() or f"Untitled {kind}"


def _labels(node: Node) -> str | None:
    labels = node.get("labels")
    nodes = labels.get("nodes") if isinstance(labels, Mapping) else None
    return ", ".join(sorted(name for label in nodes or [] if (name := _name(label)))) or None


def _fields(kind: str, node: Node) -> dict[str, str | None]:
    if kind == "issue":
        return {
            "Status": _name(node.get("state")),
            "Priority": node.get("priorityLabel"),
            "Assignee": _name(node.get("assignee")),
            "Project": _name(node.get("project")),
            "Labels": _labels(node),
        }
    if kind == "project":
        return {
            "Status": _name(node.get("status")),
            "Lead": _name(node.get("lead")),
            "Start": node.get("startDate"),
            "Target": node.get("targetDate"),
        }
    return {}


def _body(kind: str, node: Node) -> str:
    if kind == "issue":
        return str(node.get("description") or "")
    parts = [node.get("content")]
    if kind == "project":
        parts.insert(0, node.get("description"))
    return "\n\n".join(str(part) for part in parts if part)


def _entry(node: Node) -> Entry:
    """A comment, or an update of a project with its health."""
    author = (
        _name(node.get("user"))
        or _name(node.get("externalUser"))
        or _name(node.get("botActor"))
        or UNKNOWN_AUTHOR
    )
    health = _HEALTH.get(str(node.get("health")))
    name = f"{author} [{health}]" if health else author
    return Entry(name, str(node.get("body") or ""), timestamp(node.get("createdAt")))


def _parent(kind: str, node: Node) -> str | None:
    """Where the item is shown in Linear; a change of it is a move."""
    if kind == "project":
        return None
    for name in ("team", "issue", "project"):
        owner = node.get(name)
        if isinstance(owner, Mapping) and owner.get("id"):
            return f"{name}:{owner['id']}"
    return None


def _url(node: Node) -> str:
    url = str(node.get("url") or "")
    return (
        url if url.startswith("https://linear.app/") and len(url) <= 2048 else "https://linear.app"
    )


def build(scope: Scope, kind: str, node: Node, entries: Sequence[Node] = ()) -> Document:
    """The same content always gives the same text, whatever order the entries came in.

    The parent issue, shared readers, and team names stay out of the text: not everybody who can
    read the item can see them.
    """
    title = _title(kind, node)
    text = render_document(
        title,
        fields=_fields(kind, node),
        body=_body(kind, node),
        entries=[_entry(entry) for entry in sorted(entries, key=lambda e: str(e["id"]))],
    ).replace("\x00", "")
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + "\n[truncated]\n"
    item = NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=f"{kind}:{node['id']}",
        item_type=ITEM_TYPES[kind],
        title=title.replace("\x00", ""),
        source_url=_url(node),
        content_hash=hash_text(text),
        updated_at=timestamp(node.get("updatedAt")),
        sync_version=1,
        provider_parent_id=_parent(kind, node),
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        metadata={"archived": bool(node.get("archivedAt"))},
        access=item_access(kind, node),
    )
    return Document(item, text)
