"""Workspaces to choose from, and the people of a workspace."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from typing import Any

from app.domains.connectors.providers.aha.access import GROUP_PREFIX, as_id, member
from app.domains.connectors.providers.aha.client import REFUSED, AhaClient, AhaNotFoundError
from app.domains.connectors.providers.aha.config import Account
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorProviderUnavailableError,
    SourcePage,
)

USERS_PER_PAGE = 200
MAX_USER_PAGES = 200


async def _rows(client: AhaClient, path: str, key: str) -> AsyncIterator[dict[str, Any]]:
    """Every row of a list; never ends early without an error."""
    for number in range(1, MAX_USER_PAGES + 1):
        rows, more = await client.page(path, key, number, USERS_PER_PAGE)
        for row in rows:
            yield row
        if not more:
            return
    raise ConnectorProviderUnavailableError("The Aha! user list has too many pages.")


async def group_members(client: AhaClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    """A group that cannot be read is left out; a deleted workspace has no members."""
    try:
        # Only this list says who is disabled.
        enabled = {
            user_id
            async for row in _rows(client, "/users", "users")
            if row.get("enabled") is True and (user_id := as_id(row.get("id")))
        }
    except REFUSED:
        return []
    result: list[GroupMembers] = []
    for group_id in group_ids:
        workspace = as_id(group_id.removeprefix(GROUP_PREFIX))
        if not group_id.startswith(GROUP_PREFIX) or workspace is None:
            continue
        try:
            people = [
                person
                async for row in _rows(client, f"/products/{workspace}/users", "project_users")
                if (person := member(row, enabled))
            ]
        except AhaNotFoundError:
            people = []
        except REFUSED:
            continue
        result.append(GroupMembers(group_id=group_id, members=tuple(people)))
    return result


async def workspaces(
    client: AhaClient, account: Account, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    number = int(cursor) if cursor and cursor.isdecimal() else 1
    rows, more = await client.page("/products", "products", number, max(1, min(page_size, 100)))
    sources = []
    for row in rows:
        workspace = as_id(row.get("id"))
        name = str(row.get("name") or "").strip()
        if workspace is None or (query and query.casefold() not in name.casefold()):
            continue
        url = str(row.get("url") or "")
        sources.append(
            ExternalSource(
                provider_source_id=workspace,
                name=name or f"Workspace {workspace}",
                source_type="workspace",
                url=url if url.startswith(f"{account.site}/") else None,
            )
        )
    return SourcePage(sources=sources, next_cursor=str(number + 1) if more else None)
