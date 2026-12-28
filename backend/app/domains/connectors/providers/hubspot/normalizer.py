"""Pure functions: HubSpot records and notes to items and text."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.hubspot.access import record_access
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_NOTES = 500
_MAX_TEXT = 20_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


@dataclass(frozen=True)
class ObjectSpec:
    singular: str
    type_id: str
    item_type: ExternalItemType
    title_property: str
    body_property: str
    properties: tuple[str, ...]


SPECS: dict[str, ObjectSpec] = {
    "companies": ObjectSpec(
        "Company",
        "0-2",
        ExternalItemType.record,
        "name",
        "description",
        ("domain", "industry", "city", "country", "lifecyclestage"),
    ),
    "deals": ObjectSpec(
        "Deal",
        "0-3",
        ExternalItemType.record,
        "dealname",
        "description",
        ("pipeline", "dealstage", "amount", "closedate", "dealtype"),
    ),
    "tickets": ObjectSpec(
        "Ticket",
        "0-5",
        ExternalItemType.issue,
        "subject",
        "content",
        ("hs_pipeline", "hs_pipeline_stage", "hs_ticket_priority", "hs_ticket_category"),
    ),
}


@dataclass(frozen=True)
class PropertyDefinition:
    label: str
    options: Mapping[str, str]


class _TextExtractor(SafeHTMLParser):
    _BREAKS = frozenset({"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag in self._BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in self._BREAKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def plain_text(value: Any) -> str:
    raw = str(value or "")[:_MAX_TEXT]
    if "<" in raw or "&" in raw:
        parser = _TextExtractor()
        parser.feed(raw)
        parser.close()
        raw = "".join(parser.parts)
    lines = [line.strip() for line in raw.replace("\xa0", " ").split("\n")]
    return "\n".join(line for line in lines if line)


def parse_time(value: Any) -> datetime:
    """An ISO 8601 or epoch millisecond value; the epoch when missing or not readable."""
    raw = str(value or "")
    try:
        if raw.isdigit():
            return datetime.fromtimestamp(int(raw) / 1000, tz=UTC)
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def note_entry(note: dict[str, Any], owners: Mapping[str, str]) -> Entry:
    properties = note.get("properties") or {}
    author = owners.get(str(properties.get("hubspot_owner_id") or ""), "")
    return Entry(
        author=author or "Note",
        text=plain_text(properties.get("hs_note_body")),
        created_at=parse_time(properties.get("hs_timestamp") or note.get("createdAt")),
    )


def record_title(object_type: str, record: dict[str, Any]) -> str:
    spec = SPECS[object_type]
    name = plain_text((record.get("properties") or {}).get(spec.title_property))
    return " ".join(name.split())[:500] or f"{spec.singular} {record['id']}"


def render_record(
    object_type: str,
    record: dict[str, Any],
    *,
    definitions: Mapping[str, PropertyDefinition],
    extras: tuple[str, ...],
    owners: Mapping[str, str],
    notes: list[dict[str, Any]],
) -> str:
    spec = SPECS[object_type]
    properties = record.get("properties") or {}
    fields: dict[str, str | None] = {"Type": spec.singular}
    for name in (*spec.properties, *extras):
        value = str(properties.get(name) or "")
        if not value:
            continue
        definition = definitions.get(name)
        label = definition.label if definition else name
        if definition and definition.options:
            value = "; ".join(definition.options.get(part, part) for part in value.split(";"))
        fields[label] = plain_text(value)
    fields["Owner"] = owners.get(str(properties.get("hubspot_owner_id") or ""))
    return render_document(
        record_title(object_type, record),
        fields=fields,
        body=plain_text(properties.get(spec.body_property)),
        entries=[note_entry(note, owners) for note in sorted(notes, key=_note_id)],
    )


def _note_id(note: dict[str, Any]) -> int:
    return int(note["id"])


def record_url(object_type: str, record_id: str, hub_id: str) -> str:
    if not hub_id.isdigit():
        return "https://app.hubspot.com/"
    return (
        f"https://app.hubspot.com/contacts/{hub_id}/record/{SPECS[object_type].type_id}/{record_id}"
    )


def normalize_record(
    object_type: str,
    record: dict[str, Any],
    text: str,
    *,
    hub_id: str,
    organization_id: UUID,
    connection_id: UUID,
    external_source_id: UUID | None,
) -> NormalizedExternalItem:
    record_id = str(record["id"])
    properties = record.get("properties") or {}
    access = record_access()
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        external_source_id=external_source_id,
        provider_key="hubspot",
        provider_item_id=f"{object_type}:{record_id}",
        item_type=SPECS[object_type].item_type,
        title=record_title(object_type, record),
        source_url=record_url(object_type, record_id, hub_id),
        content_hash=hash_text(text),
        updated_at=parse_time(properties.get("hs_lastmodifieddate") or record.get("updatedAt")),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        access=access,
        acl_hash=access.digest(),
        metadata={"object_type": object_type},
    )
