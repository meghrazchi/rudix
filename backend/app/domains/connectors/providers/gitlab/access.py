"""Who can read a part of a project: GitLab's answers as ``ItemAccess`` and group members.

Each kind of content has its own visibility in GitLab, so each has its own mode here. Readers are
sent as "members of project N with at least role R"; ``members/all`` names them, with those of
parent groups and invited groups.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from app.domains.connectors.providers.gitlab.settings import (
    FILES,
    ISSUES,
    KINDS,
    MERGE_REQUESTS,
    WIKI,
)
from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess

PUBLIC, MEMBERS, UNKNOWN, OFF = "public", "members", "unknown", "off"

_GUEST, _PLANNER, _REPORTER = 10, 15, 20
# Guests cannot open the code or merge requests of a private project, and Planners not always.
_ROLES = {FILES: _REPORTER, ISSUES: _GUEST, MERGE_REQUESTS: _REPORTER, WIKI: _GUEST}
_CONFIDENTIAL_ROLE = _PLANNER
_FEATURES = {
    FILES: ("repository_access_level",),
    ISSUES: ("issues_access_level",),
    # Merge requests show code, so they are never more open than the code.
    MERGE_REQUESTS: ("merge_requests_access_level", "repository_access_level"),
    WIKI: ("wiki_access_level",),
}
_GROUP = re.compile(r"project:([1-9][0-9]{0,17}):([0-9]{1,2})")


def access_modes(
    project: Mapping[str, Any], kinds: Iterable[str], *, members_readable: bool
) -> dict[str, str]:
    """The mode of every kind. A missing or new value is never public.

    ``internal`` projects are open to all signed-in people of a GitLab server except external
    ones; that is not everybody here, so only their members are readers.
    """
    modes = {}
    for kind in KINDS:
        levels = [project.get(name) for name in _FEATURES[kind]]
        if kind not in kinds or "disabled" in levels:
            modes[kind] = OFF
        elif project.get("visibility") == "public" and all(lvl == "enabled" for lvl in levels):
            modes[kind] = PUBLIC
        else:
            modes[kind] = MEMBERS if members_readable else UNKNOWN
    return modes


def group_id(project_id: str, role: int) -> str:
    return f"project:{project_id}:{role}"


def parse_group_id(value: str) -> tuple[str, int] | None:
    match = _GROUP.fullmatch(value)
    return (match[1], int(match[2])) if match else None


def item_access(mode: str | None, project_id: str, kind: str) -> ItemAccess:
    if mode == PUBLIC:
        return ItemAccess.public()
    if mode == MEMBERS:
        return ItemAccess.restricted([AccessPrincipal.group(group_id(project_id, _ROLES[kind]))])
    return ItemAccess.unknown()


def confidential_access(project_id: str, *, members_readable: bool) -> ItemAccess:
    """Members from the Planner role up. GitLab also lets a Guest read the ones they wrote or are
    assigned to; they are left out here."""
    if not members_readable:
        return ItemAccess.unknown()
    return ItemAccess.restricted([AccessPrincipal.group(group_id(project_id, _CONFIDENTIAL_ROLE))])


def readers(members: Iterable[Mapping[str, Any]], role: int) -> tuple[AccessPrincipal, ...]:
    """Active members with at least ``role``. No email: the documentation does not say that a
    shown address is verified."""
    found = set()
    for member in members:
        user_id, level = member.get("id"), member.get("access_level")
        if (
            isinstance(user_id, int)
            and isinstance(level, int)
            and level >= role
            and member.get("state") == "active"
            and member.get("membership_state", "active") == "active"
        ):
            found.add(user_id)
    return tuple(AccessPrincipal.user(str(user_id)) for user_id in sorted(found))


def own_account(user: Mapping[str, Any]) -> str | None:
    """The id readers have, for an active person; tokens of projects and groups are bots."""
    user_id = user.get("id")
    if (
        type(user_id) is not int
        or user_id <= 0
        or user.get("state") != "active"
        or user.get("bot") is True
        or user.get("locked") is True
    ):
        return None
    return str(user_id)
