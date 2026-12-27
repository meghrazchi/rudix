"""The connection's settings: fixed allow-lists, defaults, and strict parsing.

Every value that reaches a ServiceNow query or a host name passes through here or through
``query.py``; anything unexpected is refused, never repaired.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.servicenow.query import SYS_ID
from app.domains.connectors.services.provider_adapter import ConnectorContentError

INSTANCE_PATTERN = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"

KNOWLEDGE = "kb_knowledge"
INCIDENT = "incident"
TABLES = (KNOWLEDGE, INCIDENT, "problem", "change_request")
DEFAULT_TABLES = (KNOWLEDGE, INCIDENT)

# Role -> the ticket tables it opens in a standard instance.
READER_ROLES: dict[str, tuple[str, ...]] = {
    "itil": (INCIDENT, "problem", "change_request"),
    "sn_incident_read": (INCIDENT,),
    "sn_problem_read": ("problem",),
    "sn_change_read": ("change_request",),
}

# Field -> label in the document. Work notes and people are left out on purpose.
TICKET_FIELDS: dict[str, str] = {
    "state": "State",
    "priority": "Priority",
    "category": "Category",
    "subcategory": "Subcategory",
    "assignment_group": "Assignment group",
    "cmdb_ci": "Configuration item",
    "close_code": "Resolution code",
    "opened_at": "Opened",
    "resolved_at": "Resolved",
    "description": "Description",
    "close_notes": "Resolution notes",
}
DEFAULT_TICKET_FIELDS = (
    "state",
    "priority",
    "category",
    "cmdb_ci",
    "close_code",
    "opened_at",
    "description",
    "close_notes",
)

DEFAULT_HISTORY_MONTHS = 24
MAX_HISTORY_MONTHS = 120
MAX_KNOWLEDGE_BASES = 200


@dataclass(frozen=True)
class ServiceNowSettings:
    instance: str
    access_token: str
    tables: tuple[str, ...]
    knowledge_base_ids: tuple[str, ...]
    history_months: int
    ticket_fields: tuple[str, ...]
    include_comments: bool
    ticket_reader_roles: tuple[str, ...]
    trust_user_emails: bool

    @property
    def base_url(self) -> str:
        return f"https://{self.instance}.service-now.com"

    def fingerprint(self) -> list[Any]:
        """What decides the content and access of items; a change needs a new read."""
        return [
            list(self.tables),
            list(self.knowledge_base_ids),
            self.history_months,
            list(self.ticket_fields),
            self.include_comments,
            list(self.ticket_reader_roles),
            self.trust_user_emails,
        ]


def _bad(name: str) -> ConnectorContentError:
    return ConnectorContentError(f"ServiceNow setting '{name}' is missing or not valid")


def _strings(raw: Mapping[str, Any], name: str, default: Iterable[str]) -> list[str]:
    value = raw.get(name)
    if value is None or value == []:
        return list(default)
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise _bad(name)
    return [entry.strip() for entry in value]


def _choices(
    raw: Mapping[str, Any], name: str, allowed: Iterable[str], default: Iterable[str]
) -> tuple[str, ...]:
    """The chosen values in the order of the allow-list, so hashes do not depend on order."""
    order = list(allowed)
    chosen = set(_strings(raw, name, default))
    if not chosen <= set(order):
        raise _bad(name)
    return tuple(entry for entry in order if entry in chosen)


def _flag(raw: Mapping[str, Any], name: str, default: bool) -> bool:
    value = raw.get(name, default)
    if not isinstance(value, bool):
        raise _bad(name)
    return value


def parse_settings(raw: Mapping[str, Any]) -> ServiceNowSettings:
    instance = raw.get("instance")
    if not isinstance(instance, str) or re.fullmatch(INSTANCE_PATTERN, instance) is None:
        raise _bad("instance")
    token = raw.get("access_token")
    if not isinstance(token, str) or not token:
        raise _bad("access_token")
    bases = _strings(raw, "knowledge_base_ids", ())
    if len(bases) > MAX_KNOWLEDGE_BASES or not all(SYS_ID.fullmatch(base) for base in bases):
        raise _bad("knowledge_base_ids")
    months = raw.get("history_months", DEFAULT_HISTORY_MONTHS)
    if type(months) is not int or not 1 <= months <= MAX_HISTORY_MONTHS:
        raise _bad("history_months")
    return ServiceNowSettings(
        instance=instance,
        access_token=token,
        tables=_choices(raw, "tables", TABLES, DEFAULT_TABLES),
        knowledge_base_ids=tuple(sorted(set(bases))),
        history_months=months,
        ticket_fields=_choices(raw, "ticket_fields", TICKET_FIELDS, DEFAULT_TICKET_FIELDS),
        include_comments=_flag(raw, "include_comments", True),
        ticket_reader_roles=_choices(raw, "ticket_reader_roles", READER_ROLES, ()),
        trust_user_emails=_flag(raw, "trust_user_emails", False),
    )
