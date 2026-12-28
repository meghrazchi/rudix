"""Users and groups of a domain, read rarely.

Egnyte allows about 1,000 requests a day, and reading everybody takes one request per 100
people. So what was read is kept for six minutes per request it took: at most about 240
requests a day per worker, however large the domain is. It stays in memory, per connection.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any
from urllib.parse import quote

from app.domains.connectors.providers.egnyte import access
from app.domains.connectors.providers.egnyte.access import Directory, Person
from app.domains.connectors.providers.egnyte.client import EgnyteClient, EgnyteNotFoundError
from app.domains.connectors.schemas.access import GroupMembers, ItemAccess
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)

KEPT_SECONDS = 86_400
_SECONDS_PER_CALL = 360
# Sooner when a folder names somebody who is not known yet.
_SECONDS_PER_CALL_LACKING = 180
_PAGE = 100
_MAX_PAGES = 300
_KEY = "directory"


class People:
    def __init__(
        self,
        client: EgnyteClient,
        memory: ScopedMemory[Directory],
        credential: dict[str, Any],
        clock: Callable[[], float],
    ) -> None:
        self._client = client
        self._memory = memory
        self._credential = credential
        self._clock = clock

    async def directory(self, *, seconds_per_call: int = _SECONDS_PER_CALL) -> Directory:
        kept = self._memory.get(self._credential, _KEY)
        if kept and self._clock() - kept.read_at < kept.calls * seconds_per_call:
            return kept
        read_at = self._clock()
        users, user_calls = await self._all("/pubapi/v2/users")
        rows, group_calls = await self._all("/pubapi/v2/groups")
        people: dict[str, Person] = dict(
            found for user in users if (found := access.parse_person(user))
        )
        groups: dict[str, str | None] = {}
        for row in rows:
            name, group_id = row.get("displayName"), row.get("id")
            if isinstance(name, str) and isinstance(group_id, str) and group_id:
                key = name.casefold()
                groups[key] = None if key in groups else group_id
        directory = Directory(people, groups, read_at, user_calls + group_calls)
        self._memory.put(self._credential, _KEY, directory)
        return directory

    async def _all(self, path: str) -> tuple[list[dict[str, Any]], int]:
        rows: list[dict[str, Any]] = []
        for calls in range(1, _MAX_PAGES + 1):
            page = await self._client.require(path, {"startIndex": len(rows) + 1, "count": _PAGE})
            found, total = page.get("resources"), page.get("totalResults")
            if type(total) is not int or not isinstance(found or [], list):
                raise ConnectorProviderUnavailableError("Egnyte sent an incomplete list")
            rows += found or []
            if len(rows) >= total:
                return rows, calls
            if not found:
                break
        raise ConnectorProviderUnavailableError("Egnyte did not finish the list of people")

    async def folder_access(self, permissions: object) -> ItemAccess:
        found, lacking = access.folder_access(permissions, await self.directory())
        if lacking:
            newer = await self.directory(seconds_per_call=_SECONDS_PER_CALL_LACKING)
            found, _ = access.folder_access(permissions, newer)
        return found

    async def group_members(self, group_ids: Sequence[str]) -> list[GroupMembers]:
        """A group that cannot be read is left out, a deleted one has no members."""
        directory = await self.directory()
        found: list[GroupMembers] = []
        for group_id in group_ids:
            base, without = access.split_group(group_id)
            try:
                members = await self._members(base, directory)
            except (ConnectorRateLimitError, ConnectorProviderUnavailableError):
                if not found:
                    raise
                # What was read is kept, the others are read in a later run.
                break
            except ConnectorPermissionError:
                continue
            if members is not None:
                people = access.principals(members - without, directory)
                found.append(GroupMembers(group_id=group_id, members=people))
        return found

    async def _members(self, base: str, directory: Directory) -> frozenset[str] | None:
        custom = access.custom_id(base)
        if custom is None:
            return access.default_members(base, directory)
        if custom not in directory.members:
            directory.calls += 1
            try:
                group = await self._client.require(f"/pubapi/v2/groups/{quote(custom, safe='')}")
            except EgnyteNotFoundError:
                directory.members[custom] = None
            else:
                rows = group.get("members")
                if not isinstance(rows, list):
                    # Not the same as an empty group.
                    return None
                directory.members[custom] = frozenset(
                    str(row.get("value")) for row in rows if isinstance(row, dict)
                )
        return directory.members[custom] or frozenset()
