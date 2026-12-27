"""Pure rules: who may read an article or a ticket, never wider than ServiceNow.

Knowledge: a person must match a "can read" criterion of the knowledge base and none of its
"cannot read" criteria, and the same again for an article with criteria or roles of its own.
ServiceNow also lets contributors, owners, and administrators read; they are left out.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from app.domains.connectors.providers.servicenow.query import SYS_ID, Row, ids_of, value_of
from app.domains.connectors.providers.servicenow.settings import (
    INCIDENT,
    READER_ROLES,
    ServiceNowSettings,
)
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

ROLE_GROUP = "role"
_ROLE_NAME = re.compile(r"[0-9A-Za-z_.-]{1,80}")
KNOWLEDGE_BASE_GROUP = "kb"
ARTICLE_GROUP = "article"

CRITERIA_LISTS = ("user", "group", "role", "company", "department", "location")
CRITERIA_FIELDS = (*CRITERIA_LISTS, "active", "advanced", "match_all")
# ServiceNow may count parts of an organization here, so a match cannot be ruled out.
_BROAD_LISTS = frozenset({"company", "department", "location"})

ARTICLE_ACCESS_FIELDS = (
    "can_read_user_criteria",
    "cannot_read_user_criteria",
    "roles",
    "sys_domain",
)


@dataclass(frozen=True)
class Criterion:
    active: bool
    match_all: bool
    # Only the filled lists.
    lists: Mapping[str, tuple[str, ...]]


def parse_criterion(row: Row) -> Criterion | None:
    """None when the criterion cannot be evaluated: a script, a hidden field, or no usable condition."""
    values = {name: value_of(row, name) for name in CRITERIA_FIELDS}
    if any(value is None for value in values.values()) or values["advanced"] != "false":
        return None
    lists = {name: ids for name in CRITERIA_LISTS if (ids := ids_of(values[name] or ""))}
    if not lists or not all(SYS_ID.fullmatch(key) for ids in lists.values() for key in ids):
        return None
    return Criterion(values["active"] == "true", values["match_all"] == "true", lists)


Criteria = Mapping[str, Criterion | None]


@dataclass(frozen=True)
class ReadRule:
    """One level of rules: ids of "can read" and "cannot read" criteria, and roles."""

    can: tuple[str, ...] = ()
    cannot: tuple[str, ...] = ()
    roles: tuple[str, ...] = ()

    @property
    def is_empty(self) -> bool:
        return not (self.can or self.cannot or self.roles)

    def is_provable(self, criteria: Criteria) -> bool:
        """At least one usable "can read" when there are any, and every "cannot read" usable."""
        if self.can and not any(criteria.get(key) for key in self.can):
            return False
        for key in self.cannot:
            criterion = criteria.get(key)
            if criterion is None or _BROAD_LISTS & set(criterion.lists):
                return False
        return True


@dataclass(frozen=True)
class KnowledgeBase:
    sys_id: str
    active: bool
    # None: its rules could not be read or cannot be evaluated.
    rule: ReadRule | None


def in_global_domain(row: Row) -> bool:
    """False for a record of one customer domain; people of other domains cannot see it."""
    return (value_of(row, "sys_domain") or "global") == "global"


def knowledge_base_rule(
    can: Iterable[str], cannot: Iterable[str], criteria: Criteria
) -> ReadRule | None:
    """A base without a "can read" criterion depends on system settings: not provable."""
    rule = ReadRule(tuple(sorted(set(can))), tuple(sorted(set(cannot))))
    return rule if rule.can and rule.is_provable(criteria) else None


def article_rule(row: Row) -> ReadRule | None:
    """The article's own rules; None when a field was not returned."""
    can, cannot, roles = (value_of(row, name) for name in ARTICLE_ACCESS_FIELDS[:3])
    if can is None or cannot is None or roles is None or not in_global_domain(row):
        return None
    names = ids_of(roles)
    if not all(_ROLE_NAME.fullmatch(name) for name in names):
        return None
    # Everybody has the role "public".
    return ReadRule(ids_of(can), ids_of(cannot), () if "public" in names else names)


def article_access(row: Row, base: KnowledgeBase | None, criteria: Criteria) -> ItemAccess:
    own = article_rule(row)
    if base is None or base.rule is None or own is None or not own.is_provable(criteria):
        return ItemAccess.unknown()
    if own.is_empty:
        return _group(KNOWLEDGE_BASE_GROUP, base.sys_id)
    return _group(ARTICLE_GROUP, value_of(row, "sys_id") or "")


def _group(kind: str, name: str) -> ItemAccess:
    return ItemAccess.restricted([AccessPrincipal.group(f"{kind}:{name}")])


def ticket_people(table: str, row: Row) -> tuple[str, ...]:
    """Who sees an incident without a role: its caller and the person who opened it."""
    if table != INCIDENT:
        return ()
    found = (value_of(row, name) for name in ("caller_id", "opened_by"))
    return tuple(sorted({person for person in found if person}))


def ticket_access(
    table: str,
    row: Row,
    settings: ServiceNowSettings,
    people: Mapping[str, AccessPrincipal],
) -> ItemAccess:
    """People on the record, and the roles an admin confirmed; ``people`` holds active ones."""
    if not in_global_domain(row):
        return ItemAccess.unknown()
    readers = [people[key] for key in ticket_people(table, row) if key in people]
    readers += [
        AccessPrincipal.group(f"{ROLE_GROUP}:{role}")
        for role in settings.ticket_reader_roles
        if table in READER_ROLES[role]
    ]
    return ItemAccess.restricted(readers) if readers else ItemAccess.unknown()
