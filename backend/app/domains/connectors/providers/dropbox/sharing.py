"""Sharing calls: who can read a shared folder or a file, resolved once per folder."""

from __future__ import annotations

import hashlib
from collections import OrderedDict
from typing import Any

from app.domains.connectors.providers.dropbox.access import (
    member_ids,
    member_principals,
    shared_access,
    verified_emails,
)
from app.domains.connectors.providers.dropbox.client import DropboxApiError, DropboxClient
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

_MAX_PAGES = 100
_ACCOUNT_BATCH = 300
_CACHE_SIZE = 5000

# Keyed by (organization, connection, epoch, shared folder). In memory only: no people
# are written to the cursor.
AccessCache = OrderedDict[tuple[str, str, str, str], ItemAccess]


async def _pages(
    client: DropboxClient, route: str, continue_route: str, argument: dict[str, Any]
) -> list[dict[str, Any]]:
    pages = [await client.rpc(route, argument)]
    seen: set[str] = set()
    while cursor := pages[-1].get("cursor"):
        if cursor in seen or len(pages) >= _MAX_PAGES:
            raise DropboxApiError("paging_limit")
        seen.add(cursor)
        pages.append(await client.rpc(continue_route, {"cursor": cursor}))
    return pages


async def _emails(client: DropboxClient, users: list[str]) -> dict[str, str | None]:
    found: dict[str, str | None] = {}
    for start in range(0, len(users), _ACCOUNT_BATCH):
        batch = users[start : start + _ACCOUNT_BATCH]
        try:
            accounts = await client.rpc_list("users/get_account_batch", {"account_ids": batch})
        except DropboxApiError:
            # Without verification the readers keep their ids and no address.
            found.update(dict.fromkeys(batch))
            continue
        found.update(verified_emails(accounts))
    return found


async def _members(client: DropboxClient, pages: list[dict[str, Any]]) -> ItemAccess:
    users, groups = member_ids(pages)
    emails = await _emails(client, users)
    return shared_access([user for user in users if user in emails], groups, emails)


async def folder_access(client: DropboxClient, shared_folder_id: str) -> ItemAccess:
    try:
        pages = await _pages(
            client,
            "sharing/list_folder_members",
            "sharing/list_folder_members/continue",
            {"shared_folder_id": shared_folder_id},
        )
    except ConnectorPermissionError:
        return ItemAccess.unknown()
    return await _members(client, pages)


async def file_access(client: DropboxClient, file_id: str) -> ItemAccess:
    """The people added to the file itself; folder members come from ``folder_access``."""
    try:
        pages = await _pages(
            client,
            "sharing/list_file_members",
            "sharing/list_file_members/continue",
            {"file": file_id, "include_inherited": False},
        )
    except ConnectorPermissionError:
        return ItemAccess.unknown()
    return await _members(client, pages)


async def cached_folder_access(
    client: DropboxClient, cache: AccessCache, key: tuple[str, str, str, str]
) -> ItemAccess:
    if key not in cache:
        cache[key] = await folder_access(client, key[3])
        while len(cache) > _CACHE_SIZE:
            cache.popitem(last=False)
    return cache[key]


async def group_members(client: DropboxClient, group_id: str) -> GroupMembers:
    """Active team members of a group. Needs a team-linked token."""
    argument = {"group": {".tag": "group_id", "group_id": group_id}, "limit": 1000}
    try:
        page = await client.rpc("team/groups/members/list", argument, as_user=False)
        pages = [page]
        seen: set[str] = set()
        while page.get("has_more"):
            cursor = str(page.get("cursor") or "")
            if not cursor or cursor in seen or len(pages) >= _MAX_PAGES:
                raise DropboxApiError("paging_limit")
            seen.add(cursor)
            page = await client.rpc(
                "team/groups/members/list/continue", {"cursor": cursor}, as_user=False
            )
            pages.append(page)
    except DropboxApiError as exc:
        if exc.has("group_not_found"):
            return GroupMembers(group_id=group_id)
        raise
    profiles = [m.get("profile") or {} for p in pages for m in p.get("members") or []]
    return GroupMembers(group_id=group_id, members=member_principals(profiles))


async def shared_folders_digest(client: DropboxClient) -> str:
    """Changes when a folder is shared, unshared, joined, or left."""
    pages = await _pages(
        client, "sharing/list_folders", "sharing/list_folders/continue", {"limit": 1000}
    )
    ids = sorted(str(e.get("shared_folder_id")) for page in pages for e in page.get("entries", []))
    return hashlib.sha256("\n".join(ids).encode()).hexdigest()[:16]
