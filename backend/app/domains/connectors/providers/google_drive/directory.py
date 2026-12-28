"""People of Google groups and of whole domains, from the Directory API.

Both scopes are optional and need an administrator of Google Workspace. Without them the groups
stay without members, so what is shared with a group only is closed.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.google_drive.access import (
    address,
    domain_of,
    split_group_id,
)
from app.domains.connectors.providers.google_drive.client import DriveClient, DriveNotFoundError
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

GROUP_SCOPE = "https://www.googleapis.com/auth/admin.directory.group.member.readonly"
USER_SCOPE = "https://www.googleapis.com/auth/admin.directory.user.readonly"
_ROOT = "https://admin.googleapis.com/admin/directory/v1"
_MAX_REQUESTS = 200


async def read_groups(
    client: DriveClient, group_ids: Sequence[str], scopes: Collection[str]
) -> list[GroupMembers]:
    """The groups that could be read in full. A group left out keeps its stored members."""
    found = []
    left = _MAX_REQUESTS
    for group in group_ids:
        name, domain, is_domain = split_group_id(group)
        if (USER_SCOPE if is_domain else GROUP_SCOPE) not in scopes:
            continue
        try:
            rows, left = await _rows(client, name, is_domain=is_domain, left=left)
        except DriveNotFoundError:
            # Deleted, or not of this Workspace: nobody gets in through it.
            found.append(GroupMembers(group_id=group))
            continue
        except (ConnectorPermissionError, ConnectorContentError):
            continue
        if rows is None:
            # The next run starts with the groups that were not read.
            break
        people = _users(rows) if is_domain else _members(rows, domain)
        found.append(GroupMembers(group_id=group, members=tuple(people)))
    return found


async def _rows(
    client: DriveClient, name: str, *, is_domain: bool, left: int
) -> tuple[list[dict[str, Any]] | None, int]:
    """All entries of a list, or None when the requests of this call are used up."""
    if is_domain:
        url, field = f"{_ROOT}/users", "users"
        known = "id,primaryEmail,suspended,archived"
        params: dict[str, Any] = {"domain": name, "maxResults": 500}
    else:
        url, field = f"{_ROOT}/groups/{quote(name, safe='')}/members", "members"
        known = "id,email,type,status"
        params = {"includeDerivedMembership": "true", "maxResults": 200}
    params["fields"] = f"nextPageToken,{field}({known})"
    rows: list[dict[str, Any]] = []
    token = None
    while left > 0:
        left -= 1
        page, token = await client.directory_page(url, field, params, token)
        rows += page
        if token is None:
            return rows, left
    return None, left


def _person(row: dict[str, Any], email: str | None) -> AccessPrincipal | None:
    # The Directory has other ids than the permissions of Drive; people are matched by address.
    number = str(row.get("id") or "").strip()
    return AccessPrincipal.user(f"directory:{number}", email) if number and email else None


def _members(rows: list[dict[str, Any]], domain: str | None) -> list[AccessPrincipal]:
    """People with an active account. Members of nested groups are in the list already."""
    people = []
    for row in rows:
        email = address(row.get("email"))
        if row.get("type") != "USER" or row.get("status") != "ACTIVE" or email is None:
            continue
        if domain is None or domain_of(email) == domain:
            people.append(_person(row, email))
    return [person for person in people if person is not None]


def _users(rows: list[dict[str, Any]]) -> list[AccessPrincipal]:
    people = [
        _person(row, address(row.get("primaryEmail")))
        for row in rows
        if row.get("suspended") is False and row.get("archived") is False
    ]
    return [person for person in people if person is not None]
