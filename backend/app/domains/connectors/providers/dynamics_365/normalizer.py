"""Dataverse rows to items and text."""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.dynamics_365.access import record_access
from app.domains.connectors.providers.dynamics_365.client import FORMATTED, Row, checked_id
from app.domains.connectors.providers.dynamics_365.html_text import html_to_text
from app.domains.connectors.providers.dynamics_365.registration import PROVIDER_KEY
from app.domains.connectors.providers.dynamics_365.tables import Column, Plan
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

_MAX_TITLE = 255
# A field of plain text may hold "<" too; only a real tag makes it HTML.
_TAG = re.compile(
    r"</?(?:a|b|br|div|em|font|h[1-6]|i|img|li|ol|p|span|strong|style|table|td|tr|u|ul)\b[^<>]*>",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Record:
    """A row with its notes, as read together."""

    row: Row
    notes: Sequence[Row] = ()
    # Some notes, or the long texts of the row, were too large to read.
    notes_missing: bool = False
    text_missing: bool = False


@dataclass(frozen=True)
class RenderedRecord:
    item: NormalizedExternalItem
    content: bytes

    @property
    def access(self) -> ItemAccess:
        assert self.item.access is not None
        return self.item.access


def parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ConnectorProviderUnavailableError(
            "Dynamics 365 sent a record without a valid time."
        ) from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def column_text(column: Column, row: Row) -> str | None:
    value = row.get(column.name)
    if value is None or value == "":
        return None
    # Choices, amounts, dates, and languages as people see them.
    text = str(row.get(f"{column.name}{FORMATTED}") or value)
    return html_to_text(text) if column.rich and _TAG.search(text) else text


def item_id(kind: str, record_id: str) -> str:
    return f"{kind}:{record_id}"


def render_record(
    plan: Plan, record: Record, *, organization_id: str, connection_id: str, origin: str
) -> RenderedRecord:
    row, table = record.row, plan.table
    record_id = checked_id(row.get(table.key))
    values = {c.name: column_text(c, row) for c in table.columns if c.name in plan.columns}
    parts = [value for name in table.title if (value := values.get(name))]
    title = " ".join(": ".join(parts).split()) or record_id
    if plan.kind != "knowledge" or not parts:
        title = f"{table.label} {title}"
    title = title[:_MAX_TITLE].strip()
    body = "\n\n".join(
        f"{c.label}:\n{values[c.name]}" for c in table.columns if c.rich and values.get(c.name)
    )
    missing = [
        note
        for flag, note in (
            (record.text_missing, "The long texts of this record are too large to sync."),
            (record.notes_missing, "Some notes of this record are not included."),
        )
        if flag
    ]
    text = render_document(
        title,
        fields={c.label: values.get(c.name) for c in table.columns if not c.rich},
        body="\n\n".join(part for part in (body, *missing) if part),
        entries=_entries(record.notes),
    )
    access = record_access(plan, row, has_notes=bool(record.notes))
    times = [parse_time(entry.get("modifiedon")) for entry in (row, *record.notes)]
    item = NormalizedExternalItem(
        organization_id=UUID(organization_id),
        connection_id=UUID(connection_id),
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id(plan.kind, record_id),
        item_type=ExternalItemType.record,
        title=title,
        source_url=f"{origin}/main.aspx?etn={table.logical_name}&pagetype=entityrecord"
        f"&id={record_id}",
        content_hash=hash_text(text),
        updated_at=max(times),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
        metadata={"table": table.logical_name},
    )
    return RenderedRecord(item, text.encode())


def _entries(notes: Sequence[Row]) -> list[Entry]:
    """Notes without their author: the text is the knowledge, not the person."""
    entries = []
    for note in sorted(notes, key=lambda row: str(row.get("annotationid"))):
        texts = (
            column_text(Column("subject", ""), note),
            column_text(Column("notetext", "", rich=True), note),
        )
        text = "\n".join(value for value in texts if value)
        entries.append(Entry("Note", text, parse_time(note.get("createdon"))))
    return entries
