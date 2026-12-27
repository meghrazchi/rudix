"""Pure functions: who can open a call, from Gong's permission profiles.

A profile belongs to one workspace and says whose calls its people can open: all, their own,
those of their reports, of their manager's team, or of chosen teams. The items name groups, and
``fetch_group_members`` works out their people in every run, so a change of a profile, a
manager, or an account arrives without touching the calls:

- ``all:<workspace>``: people whose profile opens every call of the workspace;
- ``part:<workspace>:<user>``: who can open a call because this person took part in it;
- ``own:<workspace>:<user>``: only this person, for private calls.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.gong.config import GONG_ID
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess

_GROUP = re.compile(r"(?:all:([0-9]{1,20})|(part|own):([0-9]{1,20}):([0-9]{1,20}))", re.ASCII)
# ``account`` follows the CRM, which Rudix cannot read, and ``none`` opens nothing.
_LEVELS = frozenset({"all", "own", "report-to-them", "managers-team"})


def user_id_of(value: Any) -> str | None:
    return value if isinstance(value, str) and GONG_ID.fullmatch(value) else None


def colleagues(call: Mapping[str, Any], *, attended: bool) -> set[str]:
    """Gong users of the company on the call and its owner; nobody from outside."""
    people = {user_id_of(call["metaData"].get("primaryUserId"))}
    for party in call["parties"]:
        was_there = "Attendee" in (party.get("methods") or ())
        if party.get("affiliation") == "Internal" and (was_there or not attended):
            people.add(user_id_of(party.get("userId")))
    return {person for person in people if person}


def call_access(call: Mapping[str, Any], workspace: str) -> ItemAccess:
    """Closed when the call does not say where it belongs, who took part, or if it is private."""
    meta, parties = call["metaData"], call.get("parties")
    private = meta.get("isPrivate")
    if meta.get("workspaceId") != workspace or not isinstance(private, bool):
        return ItemAccess.unknown()
    if not isinstance(parties, list) or not all(isinstance(party, dict) for party in parties):
        return ItemAccess.unknown()
    kind = "own" if private else "part"
    groups = [f"{kind}:{workspace}:{user}" for user in colleagues(call, attended=private)]
    if not private:
        groups.append(f"all:{workspace}")
    return ItemAccess.restricted(AccessPrincipal.group(group) for group in groups)


@dataclass(frozen=True)
class Rule:
    """The call access of one permission profile and the people who have it."""

    level: str
    # Managers whose reports' calls are open too.
    leads: frozenset[str]
    people: frozenset[str]

    @classmethod
    def of(cls, profile: Mapping[str, Any], users: Sequence[Mapping[str, Any]]) -> Rule:
        access = profile.get("callsAccess")
        access = access if isinstance(access, dict) else {}
        leads = access.get("teamLeadIds")
        return cls(
            level=str(access.get("permissionLevel") or ""),
            leads=frozenset(map(str, leads)) if isinstance(leads, list) else frozenset(),
            people=frozenset(str(user.get("id")) for user in users),
        )


@dataclass(frozen=True)
class Directory:
    """The people of the company and the profiles of one workspace."""

    workspace: str
    # Active users only.
    emails: Mapping[str, str | None]
    managers: Mapping[str, str]
    rules: tuple[Rule, ...]

    @classmethod
    def of(
        cls, workspace: str, users: Sequence[Mapping[str, Any]], rules: Sequence[Rule]
    ) -> Directory:
        return cls(
            workspace=workspace,
            emails={
                str(user.get("id")): str(user.get("emailAddress") or "") or None
                for user in users
                if user.get("active") is True
            },
            managers={
                str(user.get("id")): str(user["managerId"])
                for user in users
                if user.get("managerId")
            },
            rules=tuple(rule for rule in rules if rule.level in _LEVELS),
        )

    def group(self, group_id: str) -> GroupMembers:
        """The people of a group; nobody for another workspace than the chosen one."""
        found = _GROUP.fullmatch(group_id)
        people: set[str] = set()
        if found and found[1] == self.workspace:
            people = self._see_everything()
        elif found and found[3] == self.workspace:
            people = self._self(found[4])
            if found[2] == "part":
                people |= self._see_calls_of(found[4])
        return GroupMembers(
            group_id=group_id,
            members=tuple(
                AccessPrincipal.user(person, self.emails[person])
                for person in sorted(people)
                if person in self.emails
            ),
        )

    def _see_everything(self) -> set[str]:
        return {p for rule in self.rules if rule.level == "all" for p in rule.people}

    def _self(self, user: str) -> set[str]:
        return {user} if any(user in rule.people for rule in self.rules) else set()

    def _see_calls_of(self, user: str) -> set[str]:
        above = set(self._above(user))
        direct = self.managers.get(user)
        found: set[str] = set()
        for rule in self.rules:
            if rule.leads & above:
                found |= rule.people
            elif rule.level == "report-to-them":
                found |= rule.people & above
            elif rule.level == "managers-team":
                # The same manager, or the manager of the person who asks.
                found |= {
                    person
                    for person in rule.people
                    if (lead := self.managers.get(person)) and lead in (user, direct)
                }
        return found

    def _above(self, user: str) -> Iterator[str]:
        """The manager, the manager's manager, and so on, also when they form a circle."""
        seen = {user}
        while (manager := self.managers.get(user)) and manager not in seen:
            seen.add(manager)
            yield manager
            user = manager
