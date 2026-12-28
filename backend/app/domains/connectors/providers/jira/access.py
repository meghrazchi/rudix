"""Jira permissions to ``ItemAccess``. Pure functions.

An issue is visible to people who hold "Browse Projects" and, when it has a security level, who
are also in that level. A reader list can only add people, not intersect them. So an item names
groups of our own (``GroupRef``), and their members are worked out once per run. That also
carries a change of a role or group to every issue without touching the issues.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess
from app.domains.connectors.sdk.content_hash import hash_dict

BROWSE = "BROWSE_PROJECTS"
_ISSUE_PEOPLE = {"reporter", "assignee"}


@dataclass(frozen=True)
class Audience:
    """Who a project or a security level admits."""

    readable: bool = True
    everyone: bool = False
    users: frozenset[str] = frozenset()
    groups: frozenset[str] = frozenset()
    roles: frozenset[str] = frozenset()
    # "reporter" and "assignee": people who differ per issue.
    issue_people: frozenset[str] = frozenset()
    # Some holders are of a kind this connector cannot resolve; they are left out.
    partial: bool = False

    @property
    def fixed(self) -> bool:
        """Whether it names people who are the same for every issue."""
        return bool(self.users or self.groups or self.roles)

    def outline(self) -> list[Any]:
        """What the reader list of an item depends on, without the people themselves."""
        return [
            self.readable,
            self.everyone,
            self.fixed,
            sorted(self.issue_people),
            self.partial,
        ]


UNREADABLE = Audience(readable=False)
# Security level id to its audience; None when the levels cannot be read.
Levels = Mapping[str, Audience] | None


def parse_holders(holders: Iterable[object], *, lead: str | None) -> Audience:
    users: set[str] = set()
    groups: set[str] = set()
    roles: set[str] = set()
    people: set[str] = set()
    everyone = partial = False
    for holder in holders:
        data = holder if isinstance(holder, dict) else {}
        kind = str(data.get("type") or "").lower()
        parameter, value = data.get("parameter"), data.get("value")
        if kind == "anyone" or (kind == "applicationrole" and parameter is None and value is None):
            # The public, or "any logged in user".
            everyone = True
        elif kind == "user" and (value or parameter):
            users.add(str(value or parameter))
        elif kind == "group" and value:
            groups.add(str(value))
        elif kind == "projectrole" and (value or parameter):
            roles.add(str(value or parameter))
        elif kind == "projectlead" and lead:
            users.add(lead)
        elif kind in _ISSUE_PEOPLE:
            people.add(kind)
        elif kind != "sd.customer.portal.only":  # those customers cannot open Jira itself
            partial = True
    return Audience(
        everyone=everyone,
        users=frozenset(users),
        groups=frozenset(groups),
        roles=frozenset(roles),
        issue_people=frozenset(people),
        partial=partial,
    )


def parse_scheme(scheme: Mapping[str, Any], *, lead: str | None) -> Audience:
    """The people a permission scheme lets browse the project."""
    grants = scheme.get("permissions")
    if not isinstance(grants, list):
        return UNREADABLE
    return parse_holders(
        (
            grant.get("holder")
            for grant in grants
            if isinstance(grant, dict) and grant.get("permission") == BROWSE
        ),
        lead=lead,
    )


def policy_digest(project: Audience, levels: Levels, *, team_managed: bool) -> str:
    """Changes when the reader lists of the project's issues have to be written again."""
    outlines = None if levels is None else {key: level.outline() for key, level in levels.items()}
    return hash_dict([project.outline(), outlines, team_managed])[:16]


@dataclass(frozen=True)
class GroupRef:
    """A group this connector defines: the people of a project, or of a level inside it.

    With ``person`` it holds only the reporter or assignee of an issue. Being that person
    already meets one of the two conditions, so the group stands for the other one: they are in
    the level when ``level_id`` is set, else they may browse the project.
    """

    cloud_id: str
    project_id: str
    level_id: str | None = None
    person: str | None = None

    def encode(self) -> str:
        parts = [self.cloud_id, "project", self.project_id]
        if self.level_id is not None:
            parts += ["level", self.level_id]
        if self.person is not None:
            parts += ["person", self.person]
        return ":".join(parts)

    @classmethod
    def decode(cls, group_id: str) -> GroupRef | None:
        head, marker, person = group_id.partition(":person:")
        parts = head.split(":")
        if (marker and not person) or len(parts) not in (3, 5) or parts[1] != "project":
            return None
        if len(parts) == 5 and parts[3] != "level":
            return None
        level_id = parts[4] if len(parts) == 5 else None
        if not parts[2].isdigit() or not (level_id is None or level_id.isdigit()):
            return None
        return cls(parts[0], parts[2], level_id, person if marker else None)


def person_id(user: object) -> str | None:
    """The account of a Jira user; not of an app or a service desk customer."""
    if not isinstance(user, dict) or user.get("accountType") != "atlassian":
        return None
    return str(user.get("accountId") or "") or None


def _issue_people(fields: Mapping[str, Any]) -> dict[str, set[str]]:
    people: dict[str, set[str]] = {}
    for kind in sorted(_ISSUE_PEOPLE):
        if account := person_id(fields.get(kind)):
            people.setdefault(account, set()).add(kind)
    return people


def needs_levels(fields: Mapping[str, Any]) -> bool:
    """False when Jira says that the issue has no security level."""
    return "security" not in fields or fields["security"] is not None


def issue_level(
    fields: Mapping[str, Any], levels: Levels, *, team_managed: bool
) -> Audience | None:
    """The audience of the issue's restriction, None when it has no restriction."""
    raw = fields.get("issuerestriction")
    restriction = raw.get("issuerestrictions") if isinstance(raw, dict) else None
    # Team-managed projects restrict an issue in this field. It is not documented, so the only
    # value that is trusted there is an empty one.
    if restriction or (team_managed and not isinstance(restriction, dict)):
        return UNREADABLE
    security = fields.get("security")
    if security is None:
        # A left out field is only harmless when the project has no levels at all.
        return UNREADABLE if needs_levels(fields) and levels != {} else None
    level_id = str(security.get("id")) if isinstance(security, dict) else ""
    return (levels or {}).get(level_id, UNREADABLE)


def issue_access(
    cloud_id: str,
    project_id: str,
    project: Audience,
    level: Audience | None,
    fields: Mapping[str, Any],
) -> ItemAccess:
    """Readers of one issue: allowed by the project and by its level, if it has one."""
    inner = level or Audience(everyone=True)
    if not project.readable or not inner.readable:
        return ItemAccess.unknown()
    if project.everyone and inner.everyone:
        return ItemAccess.public()
    level_id = str(fields["security"]["id"]) if level else None
    readers: list[AccessPrincipal] = []

    def add_group(level_id: str | None, person: str | None = None) -> None:
        ref = GroupRef(cloud_id, project_id, level_id, person)
        readers.append(AccessPrincipal.group(ref.encode()))

    if (project.everyone or project.fixed) and (inner.everyone or inner.fixed):
        add_group(level_id)
    for account, kinds in _issue_people(fields).items():
        by_project = project.everyone or bool(kinds & project.issue_people)
        by_level = inner.everyone or bool(kinds & inner.issue_people)
        if by_project and by_level:
            readers.append(AccessPrincipal.user(account))
        elif kinds & inner.issue_people and project.fixed:
            add_group(None, account)
        elif kinds & project.issue_people and inner.fixed:
            add_group(level_id, account)
    if not readers and (project.partial or inner.partial):
        return ItemAccess.unknown()
    return ItemAccess.restricted(readers)


def own_account(user: Mapping[str, Any]) -> str | None:
    """The account id readers have; apps and portal customers are other account types."""
    account = user.get("accountId")
    if user.get("accountType") != "atlassian" or user.get("active") is not True:
        return None
    return account if isinstance(account, str) and account else None
