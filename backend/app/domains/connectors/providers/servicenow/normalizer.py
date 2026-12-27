"""Pure functions: ServiceNow records to text and ``NormalizedExternalItem``."""

from __future__ import annotations

from datetime import date
from uuid import UUID

from app.domains.connectors.providers.servicenow.access import ARTICLE_ACCESS_FIELDS
from app.domains.connectors.providers.servicenow.html_text import html_to_text
from app.domains.connectors.providers.servicenow.query import (
    SYS_ID,
    Row,
    display_of,
    parse_time,
    value_of,
)
from app.domains.connectors.providers.servicenow.settings import (
    KNOWLEDGE,
    TABLES,
    TICKET_FIELDS,
    ServiceNowSettings,
)
from app.domains.connectors.providers.servicenow.walker import UPDATED
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.metadata import build_metadata
from app.domains.connectors.sdk.transcript import render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "servicenow"
ARTICLE_FIELDS = (
    "number",
    "short_description",
    "text",
    "wiki",
    "article_type",
    "kb_category",
    "kb_knowledge_base",
    "workflow_state",
    "valid_to",
    *ARTICLE_ACCESS_FIELDS,
)
BODY_FIELDS = frozenset({"text", "wiki", "comments", "description", "close_notes"})
_TIMES = frozenset({"opened_at", "resolved_at"})
_LONG = ("description", "close_notes")
_MAX_TITLE = 500


def ticket_fields(settings: ServiceNowSettings) -> tuple[str, ...]:
    """The fields to ask for: chosen ones, and those that decide access."""
    comments = ("comments",) if settings.include_comments else ()
    needed = ("number", "short_description", "sys_domain", "caller_id", "opened_by")
    return (*needed, *settings.ticket_fields, *comments)


def item_id(table: str, sys_id: str) -> str:
    return f"{table}:{sys_id}"


def parse_item_id(provider_item_id: str) -> tuple[str, str]:
    table, _, sys_id = provider_item_id.partition(":")
    if table not in TABLES or SYS_ID.fullmatch(sys_id) is None:
        raise ConnectorContentError("This is not a ServiceNow item")
    return table, sys_id


def is_published(row: Row, today: date) -> bool:
    """Published and not past its "valid to" day, as in the ServiceNow portal."""
    valid_to = value_of(row, "valid_to") or ""
    return value_of(row, "workflow_state") == "published" and (
        not valid_to or valid_to[:10] >= today.isoformat()
    )


def _title(row: Row) -> str:
    number, name = display_of(row, "number").strip(), display_of(row, "short_description").strip()
    return ": ".join(part for part in (number, name) if part)[:_MAX_TITLE] or "Untitled"


def article_text(row: Row) -> str:
    source = "wiki" if value_of(row, "article_type") == "wiki" else "text"
    return render_document(
        _title(row),
        fields={
            "Knowledge base": display_of(row, "kb_knowledge_base"),
            "Category": display_of(row, "kb_category"),
        },
        body=html_to_text(value_of(row, source) or ""),
    )


def ticket_text(row: Row, settings: ServiceNowSettings) -> str:
    """Times come from the stored value, so a display format does not change the text."""
    short: dict[str, str | None] = {}
    sections: list[str] = []
    for name in settings.ticket_fields:
        if name in _LONG:
            text = display_of(row, name).strip()
            if text:
                sections.append(f"{TICKET_FIELDS[name]}:\n{text}")
        elif name in _TIMES:
            stored = value_of(row, name)
            short[TICKET_FIELDS[name]] = f"{stored} UTC" if stored else None
        else:
            short[TICKET_FIELDS[name]] = display_of(row, name)
    # The field "comments" holds only customer-visible entries; work notes are another field.
    comments = display_of(row, "comments").strip() if settings.include_comments else ""
    if comments:
        sections.append(f"Customer-visible comments:\n{comments}")
    return render_document(_title(row), fields=short, body="\n\n".join(sections))


def record_text(table: str, row: Row, settings: ServiceNowSettings) -> str:
    return article_text(row) if table == KNOWLEDGE else ticket_text(row, settings)


def normalize(
    table: str,
    row: Row,
    *,
    settings: ServiceNowSettings,
    access: ItemAccess,
    organization_id: str,
    connection_id: str,
    external_source_id: str | None,
    oversized: bool,
) -> NormalizedExternalItem:
    sys_id = value_of(row, "sys_id") or ""
    updated = value_of(row, UPDATED) or ""
    is_article = table == KNOWLEDGE
    path = f"kb_view.do?sys_kb_id={sys_id}" if is_article else f"{table}.do?sys_id={sys_id}"
    # The body of a record over the size limit was not read, so its time stands in for it.
    text = f"too large {updated}" if oversized else record_text(table, row, settings)
    return NormalizedExternalItem(
        organization_id=UUID(organization_id),
        connection_id=UUID(connection_id),
        external_source_id=UUID(external_source_id) if external_source_id else None,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id(table, sys_id),
        item_type=ExternalItemType.wiki_page if is_article else ExternalItemType.issue,
        title=_title(row),
        source_url=f"{settings.base_url}/{path}",
        content_hash=hash_text(text),
        updated_at=parse_time(updated),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
        metadata=build_metadata(
            table=table,
            number=display_of(row, "number") or None,
            knowledge_base_id=value_of(row, "kb_knowledge_base") if is_article else None,
        ),
    )
