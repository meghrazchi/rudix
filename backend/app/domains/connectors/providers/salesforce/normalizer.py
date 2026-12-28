"""Salesforce records to items and text."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.salesforce.access import (
    article_access,
    parse_time,
    record_access,
)
from app.domains.connectors.providers.salesforce.plan import (
    LANGUAGE,
    ObjectPlan,
    PlanField,
    checked_id,
)
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

_MAX_TITLE = 255
_BLOCKS = frozenset(
    {"p", "div", "br", "li", "tr", "table", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "pre"}
)


class _Text(SafeHTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag in _BLOCKS:
            self.parts.append("\n")
        elif tag in ("td", "th"):
            self.parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in _BLOCKS:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.parts.append(data)


def html_to_text(value: str) -> str:
    parser = _Text()
    parser.feed(value)
    parser.close()
    lines = (" ".join(line.split()) for line in "".join(parser.parts).split("\n"))
    return "\n".join(line for line in lines if line)


def field_text(field: PlanField, value: Any) -> str | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if field.type == "multipicklist":
        return ", ".join(str(value).split(";"))
    return html_to_text(str(value)) if field.html else str(value)


@dataclass(frozen=True)
class RenderedRecord:
    item: NormalizedExternalItem
    content: bytes


def item_id(plan: ObjectPlan, record: Mapping[str, Any]) -> str:
    """An article keeps its id over new versions; each language is an item of its own."""
    if not plan.is_article:
        return f"{plan.name}:{checked_id(record.get('Id'))}"
    language = str(record.get("Language"))
    if LANGUAGE.fullmatch(language) is None:
        raise ConnectorProviderUnavailableError("Salesforce returned an article without language")
    return f"{plan.name}:{checked_id(record.get('KnowledgeArticleId'))}:{language}"


def render_record(
    plan: ObjectPlan,
    record: Mapping[str, Any],
    shares: Sequence[Mapping[str, Any]],
    *,
    organization_id: str,
    connection_id: str,
    origin: str,
) -> RenderedRecord:
    record_id = checked_id(record.get("Id"))
    try:
        updated_at = parse_time(record.get("SystemModstamp"))
    except ValueError:
        raise ConnectorProviderUnavailableError(
            "Salesforce returned a record without modification time"
        ) from None
    values = {field.name: field_text(field, record.get(field.name)) for field in plan.fields}
    title = _title(plan, values, record_id)
    text = render_document(title, fields={f.label: values[f.name] for f in plan.fields})
    if plan.is_article:
        access = article_access(plan.name, plan.digest, plan.sharing, record, plan.categories)
    else:
        access = record_access(plan.name, plan.digest, plan.sharing, shares)
    item = NormalizedExternalItem(
        organization_id=UUID(organization_id),
        connection_id=UUID(connection_id),
        provider_key="salesforce",
        provider_item_id=item_id(plan, record),
        item_type=ExternalItemType.record,
        title=title,
        source_url=f"{origin}/lightning/r/{plan.name}/{record_id}/view",
        content_hash=hash_text(text),
        updated_at=updated_at,
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        access=access,
        metadata={"object": plan.name, "record_id": record_id},
    )
    return RenderedRecord(item=item, content=text.encode())


def _title(plan: ObjectPlan, values: Mapping[str, str | None], record_id: str) -> str:
    parts = [value for name in plan.title_fields if (value := values[name])]
    title = " ".join(": ".join(parts).split()) or record_id
    if plan.name == "Case" or not parts:
        title = f"{plan.label} {title}"
    return title[:_MAX_TITLE].strip()
