"""Who may read a record: groups that follow from its owner and business unit.

Readers are never listed per record. A record names up to four groups, and their people are
worked out from the security roles after every sync (``directory.py``):

- ``org``: people with organization-wide read on the table;
- ``bu``: people whose role covers the record's business unit;
- ``owner``: the owning user, with at least read on own records;
- ``team``: the members of the owning team, when a role of the team has read.

Record sharing, access teams, and manager hierarchies can only add readers in Dataverse. They
are not used, so a record is never shown to more people than there.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from app.domains.connectors.providers.dynamics_365.client import checked_id
from app.domains.connectors.providers.dynamics_365.directory import Directory
from app.domains.connectors.providers.dynamics_365.registration import CONTENT_CHOICES, GUID
from app.domains.connectors.providers.dynamics_365.tables import NOTES_KIND, Plan
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

Scope = Literal["org", "bu", "owner", "team"]
_GROUP = re.compile(
    rf"({'|'.join(CONTENT_CHOICES)}):([0-9a-f]{{16}}):([n-]):(?:(org)|(bu|owner|team):({GUID}))"
)


def record_access(plan: Plan, row: Mapping[str, Any], *, has_notes: bool) -> ItemAccess:
    unit = row.get("_owningbusinessunit_value")
    user, team = row.get("_owninguser_value"), row.get("_owningteam_value")
    if not unit or not (user or team):
        return ItemAccess.unknown()
    # A changed digest makes new groups: the text may then hold other columns.
    prefix = f"{plan.kind}:{plan.digest}:{'n' if has_notes else '-'}"
    scopes = ["org", f"bu:{checked_id(unit)}"]
    if user:
        scopes.append(f"owner:{checked_id(user)}")
    if team:
        scopes.append(f"team:{checked_id(team)}")
    return ItemAccess.restricted(AccessPrincipal.group(f"{prefix}:{scope}") for scope in scopes)


@dataclass(frozen=True)
class GroupReference:
    kind: str
    digest: str
    has_notes: bool
    scope: Scope
    target: str

    @classmethod
    def parse(cls, group_id: str) -> GroupReference | None:
        match = _GROUP.fullmatch(group_id)
        if match is None:
            return None
        scope: Any = match[4] or match[5]
        return cls(match[1], match[2], match[3] == "n", scope, match[6] or "")


def group_people(group_id: str, plans: Mapping[str, Plan], directory: Directory) -> set[str]:
    """User ids; empty for a group made under other tables, columns, or settings."""
    reference = GroupReference.parse(group_id)
    if reference is None or reference.kind not in plans:
        return set()
    plan = plans[reference.kind]
    if plan.digest != reference.digest:
        return set()
    readers = directory.readers(plan.read_privilege)
    if reference.scope == "org":
        people = readers.everywhere
    elif reference.scope == "bu":
        people = readers.by_unit.get(reference.target, set())
    elif reference.scope == "owner":
        people = readers.own & {reference.target}
    else:
        people = readers.by_team.get(reference.target, set())
    if reference.has_notes:
        # A note has its own owner and its own privilege; only "all notes" is certain.
        if NOTES_KIND not in plans:
            return set()
        people = people & directory.readers(plans[NOTES_KIND].read_privilege).everywhere
    return set(people)
