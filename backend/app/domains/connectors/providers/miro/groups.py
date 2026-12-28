"""The people of boards, the team, and the organization.

Miro names no address with a board member. Addresses come from the member list of the
organization, which only Enterprise company admins may read. An address is used only for
internal users: their domain is one the organization has claimed and verified.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.miro.access import (
    BOARD_PREFIX,
    ORGANIZATION,
    TEAM_PREFIX,
)
from app.domains.connectors.providers.miro.client import MiroClient, MiroNotFoundError, rows
from app.domains.connectors.providers.miro.config import is_board_id, is_number
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

_INTERNAL = frozenset({"organization_internal_admin", "organization_internal_user"})
_TEAM_GUEST = "organization_team_guest_user"
_BOARD_ROLES = frozenset({"viewer", "commenter", "editor", "coowner", "owner"})
_TEAM_ROLES = frozenset({"member", "admin"})
_MAX_PAGES = 500


@dataclass(frozen=True)
class Person:
    email: str | None
    role: str
    active: bool


Directory = dict[str, Person]
# One read of the organization serves all groups of a run.
DirectoryMemory = ScopedMemory[Directory]


async def _cursor_pages(
    client: MiroClient, path: str, params: dict[str, str | int]
) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    cursors: set[str] = set()
    cursor = ""
    for _ in range(_MAX_PAGES):
        page = await client.get(path, {**params, "cursor": cursor} if cursor else params)
        found += rows(page)
        cursor = str(page.get("cursor") or "")
        if not cursor:
            return found
        if cursor in cursors:
            break
        cursors.add(cursor)
    # A list that does not end is not used in part.
    raise ConnectorProviderUnavailableError("A member list of Miro does not end.")


async def _organization_id(client: MiroClient) -> str:
    """Empty for a team that belongs to no organization, or when Miro does not tell."""
    try:
        organization = (await client.get("/v1/oauth-token")).get("organization")
    except (ConnectorPermissionError, ConnectorContentError):
        return ""
    found = str(organization.get("id") or "") if isinstance(organization, dict) else ""
    return found if is_number(found) else ""


def _person(row: dict[str, Any]) -> Person:
    role = str(row.get("role") or "")
    email = str(row.get("email") or "").strip()
    usable = role in _INTERNAL and "@" in email and len(email) <= 320
    return Person(email if usable else None, role, row.get("active") is True)


async def read_directory(client: MiroClient, organization_id: str) -> Directory | None:
    """None when this account may not read the members of the organization."""
    if not organization_id:
        return None
    try:
        found = await _cursor_pages(client, f"/v2/orgs/{organization_id}/members", {"limit": 100})
    except (ConnectorPermissionError, ConnectorContentError):
        return None
    return {str(row.get("id")): _person(row) for row in found}


async def _board_members(client: MiroClient, board_id: str) -> list[str]:
    found: list[str] = []
    offset = 0
    for _ in range(_MAX_PAGES):
        page = await client.get(f"/v2/boards/{board_id}/members", {"limit": 50, "offset": offset})
        members = rows(page)
        found += [str(row.get("id")) for row in members if row.get("role") in _BOARD_ROLES]
        offset += len(members)
        total = page.get("total")
        if not members or (isinstance(total, int) and offset >= total):
            return found
    raise ConnectorProviderUnavailableError("A member list of Miro does not end.")


def _people(ids: Sequence[str], directory: Directory | None) -> tuple[AccessPrincipal, ...]:
    known = directory or {}
    return tuple(
        AccessPrincipal.user(user_id, person.email if (person := known.get(user_id)) else None)
        for user_id in dict.fromkeys(ids)
        if is_number(user_id) and (user_id not in known or known[user_id].active)
    )


async def _members(
    client: MiroClient,
    group_id: str,
    team_id: str,
    organization_id: str,
    directory: Directory | None,
) -> tuple[AccessPrincipal, ...] | None:
    """None: this group cannot be read now."""
    if group_id.startswith(BOARD_PREFIX):
        board_id = group_id.removeprefix(BOARD_PREFIX)
        if not is_board_id(board_id):
            return None
        try:
            return _people(await _board_members(client, board_id), directory)
        except MiroNotFoundError:
            return ()
    if directory is None:
        return None
    if group_id == ORGANIZATION:
        return _people(
            [key for key, person in directory.items() if person.role in _INTERNAL], directory
        )
    if group_id != f"{TEAM_PREFIX}{team_id}":
        return None
    try:
        found = await _cursor_pages(
            client, f"/v2/orgs/{organization_id}/teams/{team_id}/members", {"limit": 100}
        )
    except MiroNotFoundError:
        return ()
    members = [str(row.get("id")) for row in found if row.get("role") in _TEAM_ROLES]
    # Only people the organization lists, and no team guests.
    return _people(
        [key for key in members if key in directory and directory[key].role != _TEAM_GUEST],
        directory,
    )


async def group_members(
    client: MiroClient,
    group_ids: Sequence[str],
    *,
    team_id: str,
    memory: DirectoryMemory,
    credential: dict[str, Any],
) -> list[GroupMembers]:
    """Groups that cannot be read are left out, so their stored members stay for a while."""
    found: list[GroupMembers] = []
    try:
        organization_id = await _organization_id(client)
        directory = memory.get(credential, organization_id)
        if directory is None:
            directory = await read_directory(client, organization_id)
            if directory is not None:
                memory.put(credential, organization_id, directory)
        for group_id in group_ids:
            try:
                members = await _members(client, group_id, team_id, organization_id, directory)
            except (ConnectorPermissionError, ConnectorContentError):
                continue
            if members is not None:
                found.append(GroupMembers(group_id=group_id, members=members))
    except (ConnectorRateLimitError, ConnectorProviderUnavailableError):
        pass  # what was read so far counts, the rest stays as it was
    return found
