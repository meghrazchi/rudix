"""The connection's config values, validated before they reach a query."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.zendesk.registration import (
    DEFAULT_TICKET_FIELDS,
    TICKET_FIELDS,
)
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

DEFAULT_HISTORY_MONTHS = 24
SOLVED = ("solved", "closed")


@dataclass(frozen=True)
class Settings:
    subdomain: str
    include_articles: bool
    include_tickets: bool
    all_statuses: bool
    internal_notes: bool
    group_ids: tuple[str, ...]
    brand_ids: tuple[str, ...]
    history_months: int
    ticket_fields: tuple[str, ...]
    custom_field_ids: tuple[str, ...]


def _ids(credential: Mapping[str, Any], name: str) -> tuple[str, ...]:
    """A bad entry fails the run: dropping it would widen the filter."""
    value = credential.get(name) or []
    if not isinstance(value, list) or not all(
        re.fullmatch(r"[0-9]{1,20}", str(entry)) for entry in value
    ):
        raise ConnectorPermissionError(f"Zendesk setting '{name}' is not valid")
    return tuple(sorted({str(entry) for entry in value}))


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    months = credential.get("history_months") or DEFAULT_HISTORY_MONTHS
    if not isinstance(months, int) or not 1 <= months <= 120:
        raise ConnectorPermissionError("Zendesk setting 'history_months' is not valid")
    fields = credential.get("ticket_fields")
    chosen = DEFAULT_TICKET_FIELDS if fields is None else fields
    return Settings(
        subdomain=str(credential.get("subdomain") or ""),
        include_articles=credential.get("include_articles") is not False,
        include_tickets=credential.get("include_tickets") is not False,
        all_statuses=credential.get("include_all_ticket_statuses") is True,
        internal_notes=credential.get("include_internal_notes") is True,
        group_ids=_ids(credential, "ticket_group_ids"),
        brand_ids=_ids(credential, "brand_ids"),
        history_months=months,
        ticket_fields=tuple(name for name in TICKET_FIELDS if name in chosen),
        custom_field_ids=_ids(credential, "custom_field_ids"),
    )


def ticket_matches(ticket: Mapping[str, Any], settings: Settings) -> bool:
    """Whether the ticket belongs to the selection; a delta removes one that left it."""
    status = ticket.get("status")
    if status == "deleted" or (not settings.all_statuses and status not in SOLVED):
        return False
    if settings.group_ids and str(ticket.get("group_id")) not in settings.group_ids:
        return False
    return not settings.brand_ids or str(ticket.get("brand_id")) in settings.brand_ids
