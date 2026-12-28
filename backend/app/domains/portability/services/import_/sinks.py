"""Row sinks of the validation walk: issue collection and facts about the archive (R17-06).

Sinks run in the walk thread and see decoded, upcast rows in batches. ``FactsSink`` keeps only
what the later database checks and the plan need (distinct values and small counters), never
whole rows.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from app.domains.portability.services.import_.schemas import Issue, Severity


class Issues:
    """Collects issues, one list per severity, in the order they were found."""

    def __init__(self) -> None:
        self.items: list[Issue] = []

    def add(
        self,
        severity: Severity,
        code: str,
        message: str,
        *,
        table: str | None = None,
        column: str | None = None,
        count: int | None = None,
    ) -> None:
        self.items.append(
            Issue(
                code=code,
                severity=severity,
                message=message,
                table=table,
                column=column,
                count=count,
            )
        )

    def of(self, severity: Severity) -> list[Issue]:
        return [issue for issue in self.items if issue.severity == severity]

    @property
    def has_errors(self) -> bool:
        return any(issue.severity == "error" for issue in self.items)


class RowSink:
    """Base class: override what you need."""

    def rows(self, table: str, batch: list[dict[str, Any]]) -> None:
        """A batch of decoded rows of ``table``."""

    def end_table(self, table: str) -> None:
        """All rows of ``table`` were delivered."""

    def finish(self) -> None:
        """The archive walk is over."""


@dataclass(slots=True)
class Facts:
    org_name: str | None = None
    org_slug: str | None = None
    users: list[tuple[Any, str]] = field(default_factory=list)  # (id, normalized email)
    members: int = 0
    connections: int = 0
    provider_ids: Counter[Any] = field(default_factory=Counter)
    permissions: Counter[str] = field(default_factory=Counter)
    flags: Counter[str] = field(default_factory=Counter)
    domains: set[str] = field(default_factory=set)
    quota_limits: list[dict[str, Any]] = field(default_factory=list)


def normalize_email(email: str) -> str:
    """Same normalization as the team service: trimmed and lower case."""
    return email.strip().lower()


class FactsSink(RowSink):
    def __init__(self) -> None:
        self.facts = Facts()

    def rows(self, table: str, batch: list[dict[str, Any]]) -> None:
        handler = _HANDLERS.get(table)
        if handler is not None:
            for row in batch:
                handler(self.facts, row)


def _organization(facts: Facts, row: dict[str, Any]) -> None:
    facts.org_name = row.get("name")
    facts.org_slug = row.get("slug")


def _user(facts: Facts, row: dict[str, Any]) -> None:
    email = row.get("email")
    if isinstance(email, str):
        facts.users.append((row.get("id"), normalize_email(email)))


def _member(facts: Facts, row: dict[str, Any]) -> None:
    facts.members += 1


def _connection(facts: Facts, row: dict[str, Any]) -> None:
    facts.connections += 1
    facts.provider_ids[row.get("provider_id")] += 1


def _permission(facts: Facts, row: dict[str, Any]) -> None:
    facts.permissions[str(row.get("permission"))] += 1


def _flag(facts: Facts, row: dict[str, Any]) -> None:
    facts.flags[str(row.get("flag_name"))] += 1


def _domain(facts: Facts, row: dict[str, Any]) -> None:
    domain = row.get("domain")
    if isinstance(domain, str) and domain.strip():
        facts.domains.add(domain.strip().lower())


def _quota(facts: Facts, row: dict[str, Any]) -> None:
    limits = row.get("limits")
    if isinstance(limits, dict):
        facts.quota_limits.append(limits)


_HANDLERS = {
    "organizations": _organization,
    "users": _user,
    "organization_members": _member,
    "connector_connections": _connection,
    "custom_role_permissions": _permission,
    "org_feature_flag_overrides": _flag,
    "org_domain_verifications": _domain,
    "org_sso_configs": _domain,
    "org_quota_policy": _quota,
}
