"""Who may read a Salesforce record. Pure functions over answers of the org.

A person is a reader only when all of this is known to be true: the user is active and
internal, a profile or permission set lets them read the object, and the record is open to
them through the organization-wide default, a share row, or "View All". What is not known is
left out, so a list can be too short but never too long. Every reader is sent as a group, so
that losing the object permission or leaving a group takes effect without touching records.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

SHARING_OPEN = "open"
SHARING_PRIVATE = "private"
SHARING_UNKNOWN = "unknown"

# Share table: object -> (name, record column, level column).
SHARE_TABLES: dict[str, tuple[str, str, str]] = {
    "Case": ("CaseShare", "CaseId", "CaseAccessLevel"),
    "Account": ("AccountShare", "AccountId", "AccountAccessLevel"),
    "Opportunity": ("OpportunityShare", "OpportunityId", "OpportunityAccessLevel"),
}
_OPEN_MODELS = frozenset({"Read", "Edit", "ReadWrite", "ReadWriteTransfer", "FullAccess"})
_PRIVATE_MODELS = frozenset({"None", "Private"})
_READ_LEVELS = frozenset({"Read", "Edit", "All"})
_GROUP_ID = re.compile(
    r"(?P<object>[A-Za-z][A-Za-z0-9_]{0,79}):(?P<digest>[0-9a-f]{16}):"
    r"(?:(?P<kind>readers|viewall)|(?P<principal>user|group):(?P<id>[A-Za-z0-9]{18}))"
)

_IDENTITY = re.compile(r"https://[^/?#]+/id/00D[A-Za-z0-9]{15}/(?P<user>005[A-Za-z0-9]{15})")


@dataclass
class AccessSnapshot:
    """Permissions of the org at one moment, for the objects of a run."""

    # User -> permission sets (a profile counts as one).
    assignments: dict[str, set[str]] = field(default_factory=dict)
    # Object -> permission sets that can read it, or read all its records.
    object_readers: dict[str, set[str]] = field(default_factory=dict)
    object_viewers: dict[str, set[str]] = field(default_factory=dict)
    # "Object.Field" -> permission sets that can read it.
    field_readers: dict[str, set[str]] = field(default_factory=dict)
    models: dict[str, str] = field(default_factory=dict)

    @classmethod
    def build(
        cls,
        *,
        assignments: Iterable[Mapping[str, Any]],
        object_permissions: Iterable[Mapping[str, Any]],
        field_permissions: Iterable[Mapping[str, Any]],
        models: Iterable[Mapping[str, Any]],
        now: datetime,
    ) -> AccessSnapshot:
        snapshot = cls()
        for row in assignments:
            expires = row.get("ExpirationDate")
            if expires is None or parse_time(expires) > now:
                sets = snapshot.assignments.setdefault(row["AssigneeId"], set())
                sets.add(row["PermissionSetId"])
        for row in object_permissions:
            name = row["SobjectType"]
            snapshot.object_readers.setdefault(name, set()).add(row["ParentId"])
            if row.get("PermissionsViewAllRecords") is True:
                snapshot.object_viewers.setdefault(name, set()).add(row["ParentId"])
        for row in field_permissions:
            snapshot.field_readers.setdefault(row["Field"], set()).add(row["ParentId"])
        snapshot.models = {
            row["QualifiedApiName"]: str(row.get("InternalSharingModel")) for row in models
        }
        return snapshot

    def readers(self, name: str) -> set[str]:
        """Active internal users who may read the object at all."""
        return self._users_with(self.object_readers.get(name, set()))

    def viewers(self, name: str) -> set[str]:
        """Users who may read every record of the object, whatever its sharing."""
        return self._users_with(self.object_viewers.get(name, set()))

    def all_readers_see(self, name: str, field_name: str) -> bool:
        granting = self.field_readers.get(f"{name}.{field_name}", set())
        readers = self.readers(name)
        return bool(readers) and all(self.assignments[user] & granting for user in readers)

    def sharing(self, name: str) -> str:
        model = self.models.get(name)
        if model in _OPEN_MODELS:
            return SHARING_OPEN
        if model in _PRIVATE_MODELS and name in SHARE_TABLES:
            return SHARING_PRIVATE
        return SHARING_UNKNOWN

    def _users_with(self, permission_sets: set[str]) -> set[str]:
        return {user for user, sets in self.assignments.items() if sets & permission_sets}


def parse_time(value: Any) -> datetime:
    """A Salesforce timestamp; ValueError when it is not one."""
    parsed = datetime.fromisoformat(str(value))
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


# -- items ----------------------------------------------------------------------------


def article_access(
    name: str, digest: str, sharing: str, record: Mapping[str, Any], categories: str | None
) -> ItemAccess:
    """An uncategorized article in the internal app is open to all who can read articles.

    Which people may see a data category is not readable through the data API, so an article
    with a category is unknown. "Visible in public knowledge base" does not open it either:
    the flag does not say that a public site exists.
    """
    if sharing != SHARING_OPEN or categories is None or record.get("IsVisibleInApp") is not True:
        return ItemAccess.unknown()
    selections = record.get(categories)
    # Salesforce sends null for an empty relation; a missing key is an unread one.
    if categories not in record or (selections is not None and selections.get("totalSize") != 0):
        return ItemAccess.unknown()
    return ItemAccess.restricted([AccessPrincipal.group(f"{name}:{digest}:readers")])


def record_access(
    name: str, digest: str, sharing: str, shares: Sequence[Mapping[str, Any]]
) -> ItemAccess:
    if sharing == SHARING_OPEN:
        return ItemAccess.restricted([AccessPrincipal.group(f"{name}:{digest}:readers")])
    # A private record always has at least the row of its owner.
    if sharing != SHARING_PRIVATE or not shares:
        return ItemAccess.unknown()
    level = SHARE_TABLES[name][2]
    readers = [AccessPrincipal.group(f"{name}:{digest}:viewall")]
    for share in shares:
        principal = str(share.get("UserOrGroupId"))
        kind = {"005": "user", "00G": "group"}.get(principal[:3])
        if kind is not None and share.get(level) in _READ_LEVELS:
            readers.append(AccessPrincipal.group(f"{name}:{digest}:{kind}:{principal}"))
    return ItemAccess.restricted(readers)


# -- groups ---------------------------------------------------------------------------


@dataclass(frozen=True)
class GroupReference:
    """A group id made by this module, taken apart."""

    object_name: str
    digest: str
    kind: str
    principal_id: str | None

    @classmethod
    def parse(cls, group_id: str) -> GroupReference | None:
        match = _GROUP_ID.fullmatch(group_id)
        if match is None:
            return None
        return cls(
            match["object"], match["digest"], match["kind"] or match["principal"], match["id"]
        )


@dataclass
class Directory:
    """Groups, roles, and people of the org."""

    # Group id -> (type, related role).
    groups: dict[str, tuple[str, str | None]] = field(default_factory=dict)
    # Group id -> users and groups directly in it.
    members: dict[str, set[str]] = field(default_factory=dict)
    role_users: dict[str, set[str]] = field(default_factory=dict)
    child_roles: dict[str, set[str]] = field(default_factory=dict)
    users: set[str] = field(default_factory=set)
    # Groups asked for so far, also those that no longer exist.
    loaded: set[str] = field(default_factory=set)

    def people(self, group_id: str) -> set[str]:
        """Users of a group and its nested groups. An unsupported type adds nobody."""
        found: set[str] = set()
        seen: set[str] = set()
        waiting = [group_id]
        while waiting:
            current = waiting.pop()
            if current in seen:
                continue
            seen.add(current)
            kind, role = self.groups.get(current, ("", None))
            if kind in ("Regular", "Queue"):
                for member in self.members.get(current, set()):
                    if member.startswith("00G"):
                        waiting.append(member)
                    else:
                        found.add(member)
            elif kind == "Organization":
                found |= self.users
            elif kind == "Role" and role:
                found |= self.role_users.get(role, set())
            elif kind in ("RoleAndSubordinates", "RoleAndSubordinatesInternal") and role:
                found |= self._role_branch(role)
        return found

    def _role_branch(self, role: str) -> set[str]:
        found: set[str] = set()
        seen: set[str] = set()
        waiting = [role]
        while waiting:
            current = waiting.pop()
            if current not in seen:
                seen.add(current)
                found |= self.role_users.get(current, set())
                waiting.extend(self.child_roles.get(current, set()))
        return found


def group_people(
    reference: GroupReference, sharing: str, snapshot: AccessSnapshot, directory: Directory
) -> set[str]:
    readers = snapshot.readers(reference.object_name)
    if reference.kind == "readers":
        # The default may have been closed since the item was written.
        return readers if sharing == SHARING_OPEN else set()
    if reference.kind == "viewall":
        return readers & snapshot.viewers(reference.object_name)
    principal = str(reference.principal_id)
    if reference.kind == "user":
        return readers & {principal}
    return readers & directory.people(principal)


def own_account(sign_in: Mapping[str, Any], *, instance_url: object) -> str | None:
    """The user id in the identity address of the sign-in, only for the connected org."""
    if not instance_url or sign_in.get("instance_url") != instance_url:
        return None
    match = _IDENTITY.fullmatch(str(sign_in.get("account_id") or ""))
    return match["user"] if match else None
