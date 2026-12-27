"""Reads permission schemes, security levels, roles, and groups; each once per call."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import uuid4

from app.domains.connectors.providers.jira.access import (
    UNREADABLE,
    Audience,
    GroupRef,
    Levels,
    parse_holders,
    parse_scheme,
    person_id,
    policy_digest,
)
from app.domains.connectors.providers.jira.client import JiraClient, JiraNotFoundError
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# Refused or not visible. Rate limits, outages, and a bad token are raised instead.
_UNREADABLE_ERRORS = (ConnectorPermissionError, ConnectorContentError)

# Account id to the email Jira shows, if any.
People = dict[str, str | None]


@dataclass(frozen=True)
class ProjectPolicy:
    audience: Audience
    lead: str | None
    team_managed: bool


@dataclass
class _Expansion:
    """The people of an audience; ``people`` is None when it admits everyone."""

    people: People | None
    complete: bool


class GroupMemory:
    """Members of Jira groups, remembered for the rest of one sync run of one connection.

    The engine asks for members in small batches. Without this, every batch would read a large
    group again, person by person.
    """

    def __init__(self) -> None:
        self._entries: ScopedMemory[Any] = ScopedMemory(max_entries=500)

    def start_run(self, credential: dict[str, Any]) -> None:
        """Forget what an earlier run read: somebody may have left a group since."""
        self._entries.put(credential, "run", uuid4().hex)

    def get(self, credential: dict[str, Any], group_id: str) -> People | None:
        run = self._entries.get(credential, "run")
        found: People | None = self._entries.get(credential, (run, group_id)) if run else None
        return found

    def put(self, credential: dict[str, Any], group_id: str, people: People) -> None:
        if self._entries.get(credential, "run") is None:
            self.start_run(credential)  # a long run, or one that another worker began
        self._entries.put(credential, (self._entries.get(credential, "run"), group_id), people)


class PermissionReader:
    def __init__(self, client: JiraClient, credential: dict[str, Any], memory: GroupMemory) -> None:
        self._client = client
        self._credential = credential
        self._memory = memory
        self._projects: dict[str, ProjectPolicy] = {}
        self._levels: dict[str, Levels] = {}
        self._groups: dict[str, People | None] = {}

    async def project(self, project_id: str) -> ProjectPolicy:
        if project_id not in self._projects:
            self._projects[project_id] = await self._read_project(project_id)
        return self._projects[project_id]

    async def _read_project(self, project_id: str) -> ProjectPolicy:
        data = await self._client.get(f"project/{project_id}")
        lead = data.get("lead")
        lead_id = str(lead.get("accountId") or "") or None if isinstance(lead, dict) else None
        try:
            scheme = await self._client.get(
                f"project/{project_id}/permissionscheme", expand="permissions"
            )
            audience = parse_scheme(scheme, lead=lead_id)
        except _UNREADABLE_ERRORS:
            audience = UNREADABLE
        # Without the flag, use the stricter rules of team-managed projects.
        return ProjectPolicy(audience, lead_id, team_managed=data.get("simplified") is not False)

    async def levels(self, project_id: str) -> Levels:
        if project_id not in self._levels:
            self._levels[project_id] = await self._read_levels(project_id)
        return self._levels[project_id]

    async def _read_levels(self, project_id: str) -> Levels:
        policy = await self.project(project_id)
        if not policy.audience.readable:
            return None  # nothing is decided with them, and a 404 would be ambiguous
        try:
            scheme = await self._client.get(f"project/{project_id}/issuesecuritylevelscheme")
        except JiraNotFoundError:
            return {}  # the project is readable, so it has no scheme
        except _UNREADABLE_ERRORS:
            return None
        scheme_id, listed = str(scheme.get("id") or ""), scheme.get("levels")
        if not scheme_id.isdigit() or not isinstance(listed, list):
            return None
        holders: dict[str, list[object]] = {
            str(level.get("id")): [] for level in listed if isinstance(level, dict)
        }
        try:
            members = await self._client.pages(
                f"issuesecurityschemes/{scheme_id}/members", key="values", size=50
            )
        except JiraNotFoundError:
            members = []  # documented answer when no level has members
        except _UNREADABLE_ERRORS:
            return None
        for member in members:
            level_id = str(member.get("issueSecurityLevelId"))
            holders.setdefault(level_id, []).append(member.get("holder"))
        return {key: parse_holders(entries, lead=policy.lead) for key, entries in holders.items()}

    async def digest(self, project_id: str) -> str:
        policy = await self.project(project_id)
        levels = await self.levels(project_id)
        return policy_digest(policy.audience, levels, team_managed=policy.team_managed)

    # -- people ---------------------------------------------------------------------

    async def _group(self, group_id: str) -> People | None:
        """The people of a Jira group; None when they cannot be read."""
        if group_id not in self._groups:
            self._groups[group_id] = await self._read_group(group_id)
        return self._groups[group_id]

    async def _read_group(self, group_id: str) -> People | None:
        people = self._memory.get(self._credential, group_id)
        if people is None:
            try:
                rows = await self._client.pages(
                    "group/member", key="values", size=50, groupId=group_id
                )
                people = {
                    account: str(row.get("emailAddress") or "") or None
                    for row in rows
                    if row.get("active") is True and (account := person_id(row))
                }
            except JiraNotFoundError:
                people = {}  # deleted
            except _UNREADABLE_ERRORS:
                return None
            self._memory.put(self._credential, group_id, people)
        return people

    async def _role(self, project_id: str, role_id: str) -> tuple[set[str], set[str], bool]:
        """Accounts and groups of a project role, and whether it could be read."""
        if not role_id.isdigit():
            return set(), set(), False
        try:
            data = await self._client.get(
                f"project/{project_id}/role/{role_id}", excludeInactiveUsers="true"
            )
        except _UNREADABLE_ERRORS:
            return set(), set(), False
        actors = data.get("actors")
        if not isinstance(actors, list):
            return set(), set(), False
        users: set[str] = set()
        groups: set[str] = set()
        for actor in actors:
            data = actor if isinstance(actor, dict) else {}
            for field, key, found in (
                ("actorUser", "accountId", users),
                ("actorGroup", "groupId", groups),
            ):
                entry = data.get(field)
                if isinstance(entry, dict) and entry.get(key):
                    found.add(str(entry[key]))
        return users, groups, True

    async def _expand(self, project_id: str, audience: Audience) -> _Expansion:
        if audience.everyone:
            return _Expansion(None, complete=True)
        users, groups, complete = set(audience.users), set(audience.groups), True
        for role_id in sorted(audience.roles):
            role_users, role_groups, readable = await self._role(project_id, role_id)
            users |= role_users
            groups |= role_groups
            complete = complete and readable
        people: People = dict.fromkeys(users)
        for group_id in sorted(groups):
            members = await self._group(group_id)
            complete = complete and members is not None
            for account, email in (members or {}).items():
                people[account] = email or people.get(account)
        return _Expansion(people, complete)

    async def _resolve(self, ref: GroupRef) -> _Expansion | None:
        """The people behind a reference; None when nothing can be said about them."""
        try:
            policy = await self.project(ref.project_id)
        except JiraNotFoundError:
            return _Expansion({}, complete=True)  # deleted, or closed to the signed-in person
        if not policy.audience.readable:
            return None
        if ref.level_id is None:
            return await self._expand(ref.project_id, policy.audience)
        levels = await self.levels(ref.project_id)
        if levels is None:
            return None
        # A deleted level admits nobody.
        level = await self._expand(ref.project_id, levels.get(ref.level_id, Audience()))
        if ref.person is not None:
            return level  # as reporter or assignee they may browse the project
        return _both(await self._expand(ref.project_id, policy.audience), level)

    async def members(self, group_ids: Sequence[str], cloud_id: str) -> list[GroupMembers]:
        resolved: dict[tuple[str, str | None, bool], _Expansion | None] = {}
        answer: list[GroupMembers] = []
        for group_id in group_ids:
            ref = GroupRef.decode(group_id)
            if ref is None or ref.cloud_id != cloud_id:
                continue  # not ours, or of a site that is no longer read
            key = (ref.project_id, ref.level_id, ref.person is not None)
            if key not in resolved:
                resolved[key] = await self._resolve(ref)
            group = resolved[key]
            if group is None:
                continue
            people = group.people
            if ref.person is not None:
                found = people is None or ref.person in people
                people = {ref.person: (people or {}).get(ref.person)} if found else {}
            if people is None or (not people and not group.complete):
                continue  # everyone cannot be listed; an empty rest may only be unreadable
            answer.append(
                GroupMembers(
                    group_id=group_id,
                    members=tuple(
                        AccessPrincipal.user(account, people[account]) for account in sorted(people)
                    ),
                )
            )
        return answer


def _both(first: _Expansion, second: _Expansion) -> _Expansion:
    """The people who are in both; unreadable parts can only make the result smaller."""
    complete = first.complete and second.complete
    if first.people is None or second.people is None:
        return _Expansion(second.people if first.people is None else first.people, complete)
    shared = first.people.keys() & second.people.keys()
    return _Expansion(
        {account: first.people[account] or second.people[account] for account in shared}, complete
    )
