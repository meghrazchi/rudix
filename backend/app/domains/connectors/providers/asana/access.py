"""Who can see a project and its tasks, from Asana's answers. Pure functions.

A task has no list of readers of its own: whoever can open one of its projects can open it. So
its readers are those of its chosen projects together. Projects that were not chosen, and people
who only follow a task, are left out: that can close a task to somebody, never open it.

A project that is public in its workspace is no public document: Asana's guests cannot open it. So
it is a group too, of its members and the people of the organization.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.providers.asana.config import is_gid
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

MEMBERS = "members"
UNKNOWN = "unknown"
GONE = "gone"  # deleted at Asana
TEAM_PRIVACY = "private_to_team"
PUBLIC_PRIVACY = "public_to_workspace"
_READABLE = frozenset({PUBLIC_PRIVACY, "private", TEAM_PRIVACY})
_GROUP = "project:"


def project_mode(project: Mapping[str, Any]) -> str:
    return MEMBERS if project.get("privacy_setting") in _READABLE else UNKNOWN


def group_id(project_gid: str) -> str:
    return f"{_GROUP}{project_gid}"


def project_of_group(group: str) -> str | None:
    gid = group.removeprefix(_GROUP)
    return gid if group.startswith(_GROUP) and is_gid(gid) else None


def access_through(projects: Iterable[str], modes: Mapping[str, str]) -> ItemAccess:
    """Access of something that is in all of ``projects``; ``modes`` knows the chosen ones."""
    groups = [gid for gid in projects if modes.get(gid) == MEMBERS]
    if not groups:
        return ItemAccess.unknown()
    return ItemAccess.restricted(AccessPrincipal.group(group_id(gid)) for gid in groups)


def people(users: Iterable[object]) -> list[AccessPrincipal]:
    """People with their address: Asana accounts sign in with it."""
    return [
        AccessPrincipal.user(user["gid"], str(user.get("email") or "") or None)
        for user in users
        if isinstance(user, dict) and is_gid(user.get("gid"))
    ]


def without_guests(
    users: Iterable[Mapping[str, Any]], workspace: Mapping[str, Any]
) -> list[AccessPrincipal]:
    """People of the organization. Asana counts everybody as a guest whose address is not in one
    of its domains; its own mark for guests is in no answer the read-only scopes allow."""
    listed = workspace.get("email_domains")
    if workspace.get("is_organization") is not True or not isinstance(listed, list):
        return []
    domains = {str(domain).strip().lower() for domain in listed} - {""}
    return [
        person for person in people(users) if (person.email or "").rpartition("@")[2] in domains
    ]


def full_team_members(memberships: Iterable[Mapping[str, Any]]) -> list[AccessPrincipal]:
    """People with limited access see only the projects they were added to, not the team's."""
    return people(
        entry.get("user") for entry in memberships if entry.get("is_limited_access") is False
    )
