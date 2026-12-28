"""Freshservice folder visibility and ticket roles to ``ItemAccess``. Pure functions.

A folder is open to everybody, to all agents, or to the members of listed departments, agent
groups, or requester groups. Whatever is not provable from the folder record is unknown.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from app.domains.connectors.schemas.access import AccessPrincipal, ItemAccess, ItemAccessMode

# Folder visibility of the API.
EVERYONE = 1
LOGGED_IN = 2
AGENTS = 3
DEPARTMENTS = 4
AGENT_GROUPS = 5
REQUESTER_GROUPS = 6

AGENTS_PREFIX = "agents:"
AGENT_GROUP_PREFIX = "agentgroup:"
DEPARTMENT_PREFIX = "department:"
REQUESTER_GROUP_PREFIX = "requestergroup:"


@dataclass(frozen=True)
class Space:
    """The workspace a connection reads."""

    # 0 when the account has at most one workspace, so agents are not filtered by it.
    scope: int = 0
    # A restricted workspace is not open to everybody.
    restricted: bool = False


def agents(space: Space) -> AccessPrincipal:
    return AccessPrincipal.group(f"{AGENTS_PREFIX}{space.scope}")


def _groups(prefix: str, ids: object) -> ItemAccess:
    if not isinstance(ids, list) or not all(type(value) is int for value in ids):
        return ItemAccess.unknown()
    return ItemAccess.restricted(AccessPrincipal.group(f"{prefix}{value}") for value in ids)


def folder_access(facts: Sequence[object], *, space: Space, in_portal: bool) -> ItemAccess:
    """``facts``: visibility, department ids, agent group ids, requester group ids.
    ``in_portal``: the category is shown in a portal; without one only agents see it."""
    visibility, departments, agent_groups, requester_groups = facts
    if type(visibility) is not int:
        return ItemAccess.unknown()
    if visibility in (EVERYONE, LOGGED_IN):
        if in_portal and not space.restricted:
            return ItemAccess.public()
        return ItemAccess.restricted([agents(space)])
    if visibility == AGENTS:
        return ItemAccess.restricted([agents(space)])
    if visibility == AGENT_GROUPS:
        return _groups(f"{AGENT_GROUP_PREFIX}{space.scope}:", agent_groups)
    if visibility in (DEPARTMENTS, REQUESTER_GROUPS):
        if visibility == DEPARTMENTS:
            found = _groups(DEPARTMENT_PREFIX, departments)
        else:
            found = _groups(REQUESTER_GROUP_PREFIX, requester_groups)
        if found.mode is ItemAccessMode.restricted and not in_portal:
            return ItemAccess.restricted([])
        return found
    return ItemAccess.unknown()


def _only_agent_groups(access: ItemAccess) -> bool:
    return bool(access.readers) and all(
        reader.provider_id.startswith(AGENT_GROUP_PREFIX) for reader in access.readers
    )


def _all_agents(access: ItemAccess) -> bool:
    return len(access.readers) == 1 and access.readers[0].provider_id.startswith(AGENTS_PREFIX)


def within(child: ItemAccess, parent: ItemAccess) -> ItemAccess:
    """What a folder and a folder above it both allow. Agent groups are part of the agents."""
    if _all_agents(parent) and _only_agent_groups(child):
        return child
    if _all_agents(child) and _only_agent_groups(parent):
        return parent
    return child.narrowed_by(parent)
