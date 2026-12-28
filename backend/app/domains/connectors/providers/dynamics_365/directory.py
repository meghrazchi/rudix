"""People, teams, business units, and security roles of one environment.

Only what Dataverse states plainly counts. A role with a record filter (preview) or an unknown
depth gives nothing, and people who are disabled, unlicensed, or no persons are left out.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.dynamics_365.client import (
    DynamicsClient,
    DynamicsTooLargeError,
    Row,
    build_query,
    checked_id,
)
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError

# ``privilegedepthmask``: own records, business unit, business unit and below, everything.
BASIC, LOCAL, DEEP, GLOBAL = 1, 2, 4, 8
_DEPTHS = frozenset({BASIC, LOCAL, DEEP, GLOBAL})
# Access modes of people who work with records: Read-Write and Read.
_ACCESS_MODES = (0, 2)
_ACCESS_TEAM = 1
MAX_SMALL_PAGES = 500

_UNITS = (
    "businessunits",
    build_query(select="businessunitid,_parentbusinessunitid_value,isdisabled"),
)
_ROLES = (
    "roles",
    build_query(select="roleid,isinherited,_businessunitid_value,_parentrootroleid_value"),
)
_USERS = (
    "systemusers",
    build_query(
        select="systemuserid,_businessunitid_value,isdisabled,accessmode,applicationid,islicensed,"
        "domainname,internalemailaddress",
        filter="isdisabled eq false",
        expand="systemuserroles_association($select=roleid)",
    ),
)
_TEAMS = (
    "teams",
    build_query(
        select="teamid,teamtype,_businessunitid_value",
        filter=f"teamtype ne {_ACCESS_TEAM}",
        expand="teamroles_association($select=roleid),"
        "teammembership_association($select=systemuserid)",
    ),
)
_PRIVILEGE_COLUMNS = "roleid,privilegeid,privilegedepthmask,recordfilterid"


@dataclass(frozen=True)
class Role:
    unit: str
    root: str
    # Members of a team with this role also get it for records of their own.
    for_members: bool


@dataclass(frozen=True)
class Readers:
    """Who may read rows of one table."""

    everywhere: set[str] = field(default_factory=set)
    by_unit: dict[str, set[str]] = field(default_factory=dict)
    own: set[str] = field(default_factory=set)
    by_team: dict[str, set[str]] = field(default_factory=dict)


@dataclass
class Directory:
    # Usable people and their email, when it can be trusted.
    people: dict[str, str | None]
    user_roles: dict[str, set[str]]
    team_roles: dict[str, set[str]]
    team_members: dict[str, set[str]]
    roles: dict[str, Role]
    children: dict[str, set[str]]
    # (role, privilege) -> depth
    depths: dict[tuple[str, str], int]
    _readers: dict[str, Readers] = field(default_factory=dict)

    def readers(self, privilege: str) -> Readers:
        if privilege not in self._readers:
            self._readers[privilege] = self._work_out(privilege)
        return self._readers[privilege]

    def _work_out(self, privilege: str) -> Readers:
        everywhere: set[str] = set()
        own: set[str] = set()
        by_unit: defaultdict[str, set[str]] = defaultdict(set)
        by_team: dict[str, set[str]] = {}

        def grant(role_id: str, people: set[str]) -> int:
            depth = self._depth(role_id, privilege)
            if depth == GLOBAL:
                everywhere.update(people)
            elif depth in (LOCAL, DEEP):
                for unit in self._units(self.roles[role_id].unit, below=depth == DEEP):
                    by_unit[unit] |= people
            return depth

        for user, assigned in self.user_roles.items():
            for role_id in assigned:
                if grant(role_id, {user}):
                    own.add(user)
        for team, assigned in self.team_roles.items():
            members = self.team_members[team]
            for role_id in assigned:
                if grant(role_id, members):
                    by_team[team] = members
                    if self.roles[role_id].for_members:
                        own |= members
        return Readers(everywhere, dict(by_unit), own, by_team)

    def _depth(self, role_id: str, privilege: str) -> int:
        """0 for nothing. The copy of a role in a business unit has the rights of its root."""
        role = self.roles.get(role_id)
        if role is None:
            return 0
        own = self.depths.get((role_id, privilege))
        return self.depths.get((role.root, privilege), 0) if own is None else own

    def _units(self, start: str, *, below: bool) -> set[str]:
        found = {start}
        waiting = [start] if below else []
        while waiting:
            new = self.children.get(waiting.pop(), set()) - found
            found |= new
            waiting.extend(new)
        return found


def trusted_email(row: Row, *, trust_all: bool) -> str | None:
    """The primary email, when an administrator of the directory stands behind it.

    The primary email of a user can be typed in freely. It counts when it is the sign-in name
    too, which lies in a domain the tenant has verified, or when the admin trusts all of them.
    """
    name = str(row.get("domainname") or "").strip().lower()
    email = str(row.get("internalemailaddress") or "").strip().lower()
    if "@" not in email or "#ext#" in name:
        return None
    return email if trust_all or email == name else None


def _ids(rows: Any, key: str) -> set[str]:
    if not isinstance(rows, list):
        raise ConnectorProviderUnavailableError(
            "A Dynamics 365 list of roles or members is missing."
        )
    return {checked_id(row.get(key)) for row in rows}


async def check_readable(client: DynamicsClient) -> None:
    """Fails at setup, not in silence later, when the access tables cannot be read."""
    for entity_set, query in (_UNITS, _ROLES, _USERS, _TEAMS):
        await client.rows(entity_set, query, "odata.maxpagesize=1")
    query = build_query(select=_PRIVILEGE_COLUMNS)
    await client.rows("roleprivilegescollection", query, "odata.maxpagesize=1")


def _working_units(enabled: set[str], children: Mapping[str, set[str]]) -> set[str]:
    """Enabled units below enabled units only: a disabled one disables all below it."""
    found: set[str] = set()
    waiting = [""]
    while waiting:
        new = (children.get(waiting.pop(), set()) & enabled) - found
        found |= new
        waiting.extend(new)
    return found


async def _team_rows(client: DynamicsClient) -> list[Row]:
    """All teams with their members; in small pages when many large teams are too much at once."""
    try:
        return [row async for row in client.all_rows(*_TEAMS, "odata.maxpagesize=100")]
    except DynamicsTooLargeError:
        return [
            row
            async for row in client.all_rows(
                *_TEAMS, "odata.maxpagesize=10", max_pages=MAX_SMALL_PAGES
            )
        ]


async def load_directory(
    client: DynamicsClient, privileges: Sequence[str], *, trust_all_emails: bool
) -> Directory:
    enabled: set[str] = set()
    children: defaultdict[str, set[str]] = defaultdict(set)
    async for row in client.all_rows(*_UNITS, "odata.maxpagesize=5000"):
        unit = checked_id(row.get("businessunitid"))
        children[str(row.get("_parentbusinessunitid_value") or "").lower()].add(unit)
        if row.get("isdisabled") is False:
            enabled.add(unit)
    active_units = _working_units(enabled, children)
    roles = {
        checked_id(row.get("roleid")): Role(
            str(row.get("_businessunitid_value") or "").lower(),
            str(row.get("_parentrootroleid_value") or "").lower(),
            row.get("isinherited") == 1,
        )
        async for row in client.all_rows(*_ROLES, "odata.maxpagesize=5000")
    }
    depths: dict[tuple[str, str], int] = {}
    query = build_query(
        select=_PRIVILEGE_COLUMNS, filter=" or ".join(f"privilegeid eq {p}" for p in privileges)
    )
    async for row in client.all_rows("roleprivilegescollection", query, "odata.maxpagesize=5000"):
        depth: Any = row.get("privilegedepthmask")
        clear = depth in _DEPTHS and "recordfilterid" in row and row["recordfilterid"] is None
        key = checked_id(row.get("roleid")), checked_id(row.get("privilegeid"))
        # An unclear row counts as nothing, so that the root role is not used in its place.
        depths[key] = min(depths.get(key, GLOBAL), depth if clear else 0)
    people: dict[str, str | None] = {}
    user_roles: dict[str, set[str]] = {}
    async for row in client.all_rows(*_USERS, "odata.maxpagesize=500"):
        if (
            row.get("isdisabled") is not False
            or row.get("islicensed") is not True
            or row.get("accessmode") not in _ACCESS_MODES
            or row.get("applicationid")
            or str(row.get("_businessunitid_value") or "").lower() not in active_units
        ):
            continue
        user = checked_id(row.get("systemuserid"))
        people[user] = trusted_email(row, trust_all=trust_all_emails)
        user_roles[user] = _ids(row.get("systemuserroles_association"), "roleid")
    team_roles: dict[str, set[str]] = {}
    team_members: dict[str, set[str]] = {}
    for row in await _team_rows(client):
        team = checked_id(row.get("teamid"))
        members = _ids(row.get("teammembership_association"), "systemuserid")
        assigned = _ids(row.get("teamroles_association"), "roleid")
        if str(row.get("_businessunitid_value") or "").lower() not in active_units:
            continue  # nobody can work through a team of a disabled unit
        team_members[team] = members & people.keys()
        team_roles[team] = assigned
    return Directory(people, user_roles, team_roles, team_members, roles, children, depths)
