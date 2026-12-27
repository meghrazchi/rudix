"""Aha! JSON to text and ``NormalizedExternalItem``. Pure functions."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from html import unescape
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.aha.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_HTML_CHARS = 500_000
MAX_TEXT_CHARS = 1_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_BLOCKS = frozenset(
    "blockquote br div figure h1 h2 h3 h4 h5 h6 hr li ol p pre section table tr ul".split()
)
_TYPES = {
    "feature": ExternalItemType.issue,
    "epic": ExternalItemType.issue,
    "idea": ExternalItemType.issue,
    "release": ExternalItemType.record,
    "initiative": ExternalItemType.record,
    "goal": ExternalItemType.record,
    "page": ExternalItemType.wiki_page,
}
_PATHS = {"idea": "ideas/ideas"}


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class Requirement:
    record: Mapping[str, Any]
    comments: Sequence[Mapping[str, Any]]
    note: str = ""


def _unescape(text: str) -> str:
    """Characters written as ``&...;``. Python refuses a number of thousands of digits."""
    try:
        return unescape(text)
    except ValueError:
        return text


def _strip_tags(html: str) -> str:
    """The text between the tags, in one pass.

    Not ``html.parser``: it takes minutes on a long run of tags that are never closed.
    """
    parts: list[str] = []
    hidden = 0
    position = 0
    while position < len(html):
        opening = html.find("<", position)
        closing = -1
        if opening >= 0 and html.startswith("<!--", opening):
            closing = html.find("-->", opening + 4)
            closing = len(html) if closing < 0 else closing + 2
        elif opening >= 0:
            closing = html.find(">", opening + 1)
        if closing < 0:
            opening = len(html)
        if not hidden:
            parts.append(_unescape(html[position:opening]))
        if closing < 0:
            break
        tag = html[opening + 1 : min(closing, opening + 20)].lower().split(maxsplit=1)
        name = tag[0].strip("/") if tag else ""
        if name in ("script", "style"):
            hidden = max(0, hidden - 1) if tag[0].startswith("/") else hidden + 1
        elif name in _BLOCKS:
            parts.append("\n")
        elif name in ("td", "th"):
            parts.append(" ")
        position = closing + 1
    return "".join(parts)


def rich_text(value: object) -> str:
    """The text of a rich text field (``{"body": "<p>..."}``)."""
    html = value.get("body") if isinstance(value, Mapping) else value
    if not isinstance(html, str):
        return ""
    lines: list[str] = []
    for line in _strip_tags(html[:MAX_HTML_CHARS]).split("\n"):
        cleaned = " ".join(line.split())
        if cleaned or (lines and lines[-1]):
            lines.append(cleaned)
    return "\n".join(lines).strip()


def timestamp(value: object) -> datetime:
    """An ISO time of Aha!; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
        parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError):
        return _EPOCH


def _encodable(text: str) -> str:
    """JSON allows halves of a character, which cannot be stored or hashed."""
    return text.encode("utf-8", "replace").decode("utf-8")


def title_of(kind: str, record: Mapping[str, Any]) -> str:
    name = _encodable(str(record.get("name") or record.get("reference_num") or "")).strip()
    return name[:1024].strip() or f"{kind.capitalize()} {record.get('id')}"


def _name(value: object) -> str | None:
    name = value.get("name") if isinstance(value, Mapping) else None
    return str(name) if name else None


def _entries(comments: Sequence[Mapping[str, Any]]) -> list[Entry]:
    ordered = sorted(
        comments, key=lambda c: (timestamp(c.get("created_at")), str(c.get("id") or ""))
    )
    return [
        Entry(
            _name(comment.get("user")) or "Someone",
            rich_text(comment.get("body")),
            timestamp(comment.get("created_at")),
        )
        for comment in ordered
    ]


def _requirement_text(requirement: Requirement) -> str:
    record = requirement.record
    reference = str(record.get("reference_num") or "").strip()
    heading = f"Requirement {reference}".strip() + f": {title_of('requirement', record)}"
    text = render_document(
        heading,
        fields={"Status": _name(record.get("workflow_status"))},
        body=rich_text(record.get("description")),
        entries=_entries(requirement.comments),
    )
    return text + requirement.note


def record_text(
    kind: str,
    record: Mapping[str, Any],
    comments: Sequence[Mapping[str, Any]],
    requirements: Sequence[Requirement] = (),
    note: str = "",
) -> str:
    """Name, a few fields, the description, the requirements, and the comments."""
    tags = record.get("tags")
    fields = {
        "Type": kind.capitalize(),
        "Reference": str(record.get("reference_num") or "") or None,
        "Status": _name(record.get("workflow_status")),
        "Release": _name(record.get("release")),
        "Epic": _name(record.get("epic")),
        "Initiative": _name(record.get("initiative")),
        "Release date": str(record.get("release_date") or "") or None,
        "Start date": str(record.get("start_date") or "") or None,
        "Due date": str(record.get("due_date") or "") or None,
        "Success metric": _name(record.get("success_metric")),
        "Tags": ", ".join(sorted(str(tag) for tag in tags)) if isinstance(tags, list) else None,
    }
    # A release keeps its description as its theme.
    body = [rich_text(record.get("theme" if kind == "release" else "description"))]
    body += [_requirement_text(requirement) for requirement in requirements]
    text = render_document(
        title_of(kind, record),
        fields=fields,
        body="\n\n".join(part for part in body if part),
        entries=_entries(comments),
    )
    if len(text) > MAX_TEXT_CHARS:
        text = text[:MAX_TEXT_CHARS] + "\n[truncated]\n"
    return _encodable(text + note)


def record_item(
    scope: Scope,
    site: str,
    kind: str,
    record: Mapping[str, Any],
    *,
    record_id: str,
    workspace: str,
    text: str,
    access: ItemAccess,
) -> NormalizedExternalItem:
    url = str(record.get("url") or "")
    if not url.startswith(f"{site}/") or len(url) > 2048:
        url = f"{site}/{_PATHS.get(kind, f'{kind}s')}/{record_id}"
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=f"{kind}:{record_id}",
        # Says where the record was found, to check later whether it left.
        provider_parent_id=f"{site.removeprefix('https://')}/{workspace}",
        item_type=_TYPES[kind],
        title=title_of(kind, record),
        source_url=url,
        content_hash=hash_text(text),
        updated_at=timestamp(record.get("updated_at") or record.get("created_at")),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        metadata={"hash": hash_text(text), "kind": kind},
        access=access,
    )
