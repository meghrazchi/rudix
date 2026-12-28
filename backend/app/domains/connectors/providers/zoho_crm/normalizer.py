"""Zoho CRM rows to item texts and items. Pure functions."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID

from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.html_text import unescape
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType

_MAX_DIGITS = 100
EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
STATUS = "Record_Status__s"
_BLOCKS = frozenset({"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6"})
_TAG = re.compile(r"</?([a-zA-Z][a-zA-Z0-9]{0,20})\b[^<>]*>")
# Zoho's editor writes HTML; other texts are plain and may hold any "<".
_HTML = re.compile(
    r"</?(?:br|p|div|span|b|i|u|strong|em|ul|ol|li|a|table|tr|td|h[1-6])\b[^<>]{0,500}>"
)
# How Zoho stores a mentioned person in a note.
_MENTION = re.compile(r"crm\[user#[0-9]{1,32}#[0-9]{1,32}\]crm")


@dataclass(frozen=True)
class Column:
    api_name: str
    label: str
    kind: Literal["line", "money", "body", "lookup"] = "line"
    # The module a lookup points to.
    target: str = ""


@dataclass(frozen=True)
class Module:
    kind: str
    # Name in the web address, where a deal is still a potential.
    tab: str
    title: str
    columns: tuple[Column, ...]


MODULES: Mapping[str, Module] = {
    "Deals": Module(
        "deal",
        "Potentials",
        "Deal_Name",
        (
            Column("Amount", "Amount", "money"),
            Column("Stage", "Stage"),
            Column("Probability", "Probability (%)"),
            Column("Closing_Date", "Closing date"),
            Column("Type", "Kind"),
            Column("Lead_Source", "Lead source"),
            Column("Next_Step", "Next step"),
            Column("Account_Name", "Account", "lookup", "Accounts"),
            Column("Contact_Name", "Contact", "lookup", "Contacts"),
            Column("Owner", "Owner"),
            Column("Description", "", "body"),
        ),
    ),
    "Accounts": Module(
        "account",
        "Accounts",
        "Account_Name",
        (
            Column("Industry", "Industry"),
            Column("Account_Type", "Kind"),
            Column("Rating", "Rating"),
            Column("Website", "Website"),
            Column("Annual_Revenue", "Annual revenue", "money"),
            Column("Employees", "Employees"),
            Column("Billing_City", "City"),
            Column("Billing_Country", "Country"),
            Column("Parent_Account", "Parent account", "lookup", "Accounts"),
            Column("Owner", "Owner"),
            Column("Description", "", "body"),
        ),
    ),
    "Leads": Module(
        "lead",
        "Leads",
        "Full_Name",
        (
            Column("Company", "Company"),
            Column("Designation", "Job title"),
            Column("Lead_Status", "Status"),
            Column("Lead_Source", "Lead source"),
            Column("Industry", "Industry"),
            Column("Rating", "Rating"),
            Column("Website", "Website"),
            Column("Annual_Revenue", "Annual revenue", "money"),
            Column("No_of_Employees", "Employees"),
            Column("City", "City"),
            Column("Country", "Country"),
            Column("Owner", "Owner"),
            Column("Description", "", "body"),
        ),
    ),
    "Solutions": Module(
        "solution",
        "Solutions",
        "Solution_Title",
        (
            Column("Status", "Status"),
            Column("Owner", "Owner"),
            Column("Question", "Question", "body"),
            Column("Answer", "Answer", "body"),
        ),
    ),
}
BY_KIND = {module.kind: name for name, module in MODULES.items()}


def record_id(value: Any) -> str | None:
    """A well-formed id, safe to put into an address."""
    ok = isinstance(value, str) and value.isascii() and value.isdigit() and len(value) <= 32
    return value if ok else None


def parse_time(value: Any) -> datetime:
    """``2024-01-31T10:20:00+01:00`` in UTC; the epoch when absent or not valid."""
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else EPOCH
        return moment.astimezone(UTC) if moment.tzinfo else moment.replace(tzinfo=UTC)
    except (ValueError, OverflowError):
        return EPOCH


def stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S+00:00")


def is_live(row: Mapping[str, Any]) -> bool:
    """Drafts and records in the recycle bin are not synced."""
    return row.get(STATUS) in (None, "Available")


def _line_or_nothing(tag: re.Match[str]) -> str:
    return "\n" if tag[1].lower() in _BLOCKS else ""


def long_text(value: Any) -> str:
    """Text of a long field or note, which is plain or, from Zoho's editor, HTML."""
    text = _MENTION.sub("", value) if isinstance(value, str) else ""
    if _HTML.search(text) is None:
        return text
    # Not an HTML parser: those take minutes for a text full of open tags.
    plain = unescape(_TAG.sub(_line_or_nothing, text)).replace("\xa0", " ")
    return "\n".join(line for part in plain.split("\n") if (line := part.strip()))


def short_text(value: Any) -> str | None:
    if isinstance(value, Mapping):  # a linked record or person
        value = value.get("name")
    if isinstance(value, bool):
        return None
    if isinstance(value, Decimal):
        # "1E+999999999" is a short number, but not when it is written out.
        written_out = value.is_finite() and abs(value.adjusted()) <= _MAX_DIGITS
        return format(value, "f") if written_out else str(value)
    if isinstance(value, int):
        return str(value)
    return " ".join(value.split()) or None if isinstance(value, str) else None


def _sound(text: str) -> str:
    """Without halves of a character (Zoho shortens some texts), which cannot be stored."""
    return text.encode("utf-8", "replace").decode("utf-8")


def title_of(module: str, row: Mapping[str, Any], columns: frozenset[str]) -> str:
    shape = MODULES[module]
    name = short_text(row.get(shape.title)) if shape.title in columns else None
    return _sound(name or f"{shape.kind.capitalize()} {row['id']}")[:1024]


def record_text(
    module: str,
    row: Mapping[str, Any],
    notes: list[Mapping[str, Any]],
    *,
    columns: frozenset[str],
    currency: str,
) -> str:
    """The document of a record. Only ``columns`` are used, whatever else the answer holds."""
    fields: dict[str, str | None] = {"Type": MODULES[module].kind.capitalize()}
    body: list[str] = []
    for column in MODULES[module].columns:
        if column.api_name not in columns:
            continue
        value = row.get(column.api_name)
        if column.kind == "body":
            if text := long_text(value).strip():
                body.append(f"{column.label}:\n{text}" if column.label else text)
            continue
        text = short_text(value) or ""
        if text and column.kind == "money":
            unit = short_text(row.get("Currency")) if "Currency" in columns else None
            text = f"{text} {unit or currency}".strip()
        fields[column.label] = text
    text = render_document(
        title_of(module, row, columns),
        fields=fields,
        body="\n\n".join(body),
        entries=[_entry(note) for note in sorted(notes, key=_order)],
    )
    return _sound(text)


def _order(note: Mapping[str, Any]) -> tuple[datetime, str]:
    return parse_time(note.get("Created_Time")), str(note.get("id"))


def _entry(note: Mapping[str, Any]) -> Entry:
    title, text = short_text(note.get("Note_Title")), long_text(note.get("Note_Content"))
    return Entry(
        author=short_text(note.get("Created_By")) or short_text(note.get("Owner")) or "Note",
        text=f"{title}\n{text}" if title else text,
        created_at=parse_time(note.get("Created_Time")),
    )


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def record_item(
    module: str,
    row: Mapping[str, Any],
    text: str,
    access: ItemAccess,
    *,
    columns: frozenset[str],
    web: str,
    organization_id: UUID,
    connection_id: UUID,
    external_source_id: UUID | None,
) -> NormalizedExternalItem:
    """``web`` is the address of the customer's organization in Zoho CRM."""
    shape = MODULES[module]
    digest = text_hash(text)
    return NormalizedExternalItem(
        organization_id=organization_id,
        connection_id=connection_id,
        external_source_id=external_source_id,
        provider_key="zoho_crm",
        provider_item_id=f"{shape.kind}:{row['id']}",
        item_type=ExternalItemType.record,
        title=title_of(module, row, columns),
        source_url=f"{web}/tab/{shape.tab}/{row['id']}",
        content_hash=digest,
        updated_at=parse_time(row.get("Modified_Time")),
        sync_version=1,
        mime_type="text/plain",
        # Tells the download which text was listed.
        metadata={"text": digest},
        access=access,
    )
