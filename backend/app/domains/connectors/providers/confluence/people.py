"""Members of groups and the state of accounts, each read once per sync run."""

from __future__ import annotations

import re
from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from app.domains.connectors.providers.confluence.access import Audience
from app.domains.connectors.providers.confluence.client import (
    ConfluenceClient,
    ConfluenceNotFoundError,
)
from app.domains.connectors.sdk.memory import ScopedMemory
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

# Refused or not visible. Rate limits, outages, and a bad token are raised instead.
UNREADABLE_ERRORS = (ConnectorPermissionError, ConnectorContentError)
_GROUP_ID = re.compile(r"[\w-]{1,100}")
_USERS_PER_CALL = 250
# Groups of these kinds let their members use Confluence at all.
_ACCESS_TYPES = ("user", "admin", "site-admin")


@dataclass
class RunFacts:
    """What one run has read. The engine asks for members in small batches; without this every
    batch would read the large groups again."""

    # Group id to its accounts, each with "is known to be no guest"; None: cannot be read.
    groups: dict[str, dict[str, bool] | None] = field(default_factory=dict)
    # Account id to its address, if Confluence shows one; only active people.
    active: dict[str, str | None] = field(default_factory=dict)
    asked: set[str] = field(default_factory=set)
    # Everybody who can use Confluence, as in ``groups``.
    licensed: dict[str, bool] | None = None
    # When the run began, as in its cursor.
    began: str | None = None


class RunMemory:
    """The facts of the run of a connection. A new run begins with nothing: somebody may have
    left a group since. So does a run that comes from another worker."""

    def __init__(self) -> None:
        self._facts: ScopedMemory[RunFacts] = ScopedMemory()

    def start_run(self, credential: dict[str, Any]) -> RunFacts:
        facts = RunFacts()
        self._facts.put(credential, "run", facts)
        return facts

    def go_on(self, credential: dict[str, Any], began: str | None) -> RunFacts:
        """The facts for a page of the run that ``began`` then; None at its first page."""
        facts = self.of(credential)
        if began is None or facts.began != began:
            facts = self.start_run(credential)
        facts.began = began
        return facts

    def of(self, credential: dict[str, Any]) -> RunFacts:
        return self._facts.get(credential, "run") or self.start_run(credential)


class People:
    def __init__(self, client: ConfluenceClient, facts: RunFacts) -> None:
        self._client = client
        self._facts = facts

    async def group(self, group_id: str) -> dict[str, bool] | None:
        if group_id not in self._facts.groups:
            self._facts.groups[group_id] = await self._read_group(group_id)
        return self._facts.groups[group_id]

    async def _read_group(self, group_id: str) -> dict[str, bool] | None:
        if _GROUP_ID.fullmatch(group_id) is None:
            return None
        try:
            rows = await self._client.members(group_id)
        except ConfluenceNotFoundError:
            return {}  # deleted
        except UNREADABLE_ERRORS:
            return None
        return {
            str(row["accountId"]): row.get("isGuest") is False
            for row in rows
            if row.get("accountId")
        }

    async def licensed(self) -> dict[str, bool] | None:
        """Everybody who can use Confluence; None when that cannot be read."""
        if self._facts.licensed is None:
            self._facts.licensed = await self._read_licensed()
        return self._facts.licensed

    async def _read_licensed(self) -> dict[str, bool] | None:
        found: dict[str, bool] = {}
        try:
            for kind in _ACCESS_TYPES:
                for group in await self._client.groups_with_access(kind):
                    found |= await self.group(str(group.get("id") or "")) or {}
        except UNREADABLE_ERRORS:
            return None
        # At least the connected account can use Confluence, so an empty list is no answer.
        return found or None

    async def of(self, audience: Audience) -> tuple[set[str], bool]:
        """The accounts of an audience that can use Confluence, and whether all could be read."""
        licensed = await self.licensed()
        if licensed is None:
            return set(), False
        if audience.everyone:
            return set(licensed), True
        found, complete = set(audience.users), True
        if audience.licensed:
            found |= {account for account, is_no_guest in licensed.items() if is_no_guest}
        for group_id in sorted(audience.groups):
            members = await self.group(group_id)
            complete = complete and members is not None
            found |= set(members or {})
        return found & licensed.keys(), complete

    async def active(self, accounts: Collection[str]) -> dict[str, str | None]:
        """The active people among ``accounts``, with their address when Confluence shows it."""
        facts = self._facts
        missing = sorted(set(accounts) - facts.asked)
        for start in range(0, len(missing), _USERS_PER_CALL):
            batch = missing[start : start + _USERS_PER_CALL]
            for row in await self._client.users(batch):
                account = str(row.get("accountId") or "")
                is_person = row.get("accountType") == "atlassian"
                if is_person and row.get("accountStatus") == "active" and account in batch:
                    facts.active[account] = str(row.get("email") or "") or None
            facts.asked.update(batch)
        return {account: facts.active[account] for account in accounts if account in facts.active}
