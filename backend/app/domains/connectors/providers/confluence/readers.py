"""Reads who may open a page: permissions of its space, and restrictions on the way to it.

Within one adapter call each space, page, and folder is read once. Nothing of it is kept for the
next call: a restriction that was set must show at once.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from typing import Any

from app.domains.connectors.providers.confluence.access import (
    FOLDER,
    OPEN,
    PAGE,
    UNREADABLE,
    Audience,
    GroupRef,
    Restriction,
    folder_restriction,
    page_restriction,
    space_audience,
)
from app.domains.connectors.providers.confluence.client import (
    ConfluenceClient,
    ConfluenceNotFoundError,
)
from app.domains.connectors.providers.confluence.people import (
    UNREADABLE_ERRORS,
    People,
    RunFacts,
)
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers, ItemAccess
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

RESTRICTION_EXPAND = "restrictions.read.restrictions.user,restrictions.read.restrictions.group"
_PAGES_PER_SEARCH = 50
_AT_ONCE = 5
# Open spaces are checked again before each delta, so there cannot be any number of them.
MAX_OPEN_SPACES = 100
_NODE_KINDS = {"page": PAGE, "folder": FOLDER}

# (cql, expand, limit) -> entries of a content search
Find = Callable[[str, str, int], Awaitable[list[dict[str, Any]]]]


class Readers:
    def __init__(
        self,
        client: ConfluenceClient,
        find: Find,
        facts: RunFacts,
        *,
        open_spaces: Iterable[str] = (),
    ) -> None:
        self._client = client
        self._find = find
        self._people = People(client, facts)
        self._spaces: dict[str, Audience | None] = {}
        self._roles: list[dict[str, Any]] | None = None
        self._anonymous: bool | None = None
        self._nodes: dict[str, Restriction] = {}
        self._calls = asyncio.Semaphore(_AT_ONCE)
        # Spaces anybody on the web can read, found in this pass.
        self.open_spaces = set(open_spaces)

    # -- pages ------------------------------------------------------------------------------

    async def of_pages(self, pages: Sequence[dict[str, Any]]) -> list[ItemAccess]:
        """``pages`` as the search returns them, with space, ancestors, and restrictions."""
        ways = await asyncio.gather(*(self._way_to(page) for page in pages))
        for page in pages:
            self._nodes[f"{PAGE}{page['id']}"] = page_restriction(page)
        await self._read_nodes(node for way in ways for node in way or ())
        return [
            await self._access(page, way) if way is not None else ItemAccess.unknown()
            for page, way in zip(pages, ways, strict=True)
        ]

    async def of_page_ids(self, page_ids: Sequence[str]) -> dict[str, ItemAccess]:
        found: list[dict[str, Any]] = []
        for start in range(0, len(page_ids), _PAGES_PER_SEARCH):
            batch = page_ids[start : start + _PAGES_PER_SEARCH]
            expand = f"space,ancestors,{RESTRICTION_EXPAND}"
            found += await self._find(_with_ids(batch), expand, len(batch))
        return dict(
            zip([str(page["id"]) for page in found], await self.of_pages(found), strict=True)
        )

    async def _way_to(self, page: dict[str, Any]) -> list[str] | None:
        """The page and everything above it, or None when that is not known for certain."""
        page_id = str(page["id"])
        if not page_id.isdigit():
            return None
        try:
            async with self._calls:
                above = await self._client.ancestors(page_id)
        except UNREADABLE_ERRORS:
            return None
        # The search names ancestors too. Both lists count, so that none can be missed.
        known = page.get("ancestors")
        listed = [entry for entry in known if isinstance(entry, dict)] if known else []
        way = [f"{PAGE}{page_id}"]
        for entry in [*(above if above is not None else [{}]), *listed]:
            kind = _NODE_KINDS.get(str(entry.get("type")))
            if kind is None or not str(entry.get("id")).isdigit():
                return None
            way.append(f"{kind}{entry['id']}")
        return way

    async def _access(self, page: dict[str, Any], way: list[str]) -> ItemAccess:
        space_id = str((page.get("space") or {}).get("id") or "")
        if not space_id.isdigit() or any(not self._nodes[node].readable for node in way):
            return ItemAccess.unknown()
        try:
            space = await self._space(space_id)
        except ConfluenceNotFoundError:
            space = None
        if space is None:
            return ItemAccess.unknown()
        restricted = {node for node in way if self._nodes[node].audience is not None}
        if space.everyone and not restricted:
            if space_id in self.open_spaces or len(self.open_spaces) < MAX_OPEN_SPACES:
                self.open_spaces.add(space_id)
                return ItemAccess.public()
        name = GroupRef(self._client.cloud_id, space_id, tuple(sorted(restricted))).encode()
        if name is None:
            return ItemAccess.unknown()
        return ItemAccess.restricted([AccessPrincipal.group(name)])

    # -- restrictions -----------------------------------------------------------------------

    async def _read_nodes(self, nodes: Iterable[str]) -> None:
        missing = sorted(set(nodes) - self._nodes.keys())
        pages = [node[1:] for node in missing if node[0] == PAGE]
        for start in range(0, len(pages), _PAGES_PER_SEARCH):
            batch = pages[start : start + _PAGES_PER_SEARCH]
            entries = await self._find(_with_ids(batch), RESTRICTION_EXPAND, len(batch))
            by_id = {str(entry["id"]): entry for entry in entries}
            for page_id in batch:
                # A page that is not returned is hidden from the account, so nothing is known.
                self._nodes[f"{PAGE}{page_id}"] = (
                    page_restriction(by_id[page_id]) if page_id in by_id else UNREADABLE
                )
        folders = [node for node in missing if node[0] == FOLDER]
        found = await asyncio.gather(*(self._folder(node[1:]) for node in folders))
        self._nodes |= dict(zip(folders, found, strict=True))

    async def _folder(self, folder_id: str) -> Restriction:
        try:
            async with self._calls:
                state = await self._client.folder_state(folder_id)
                if state in ("OPEN", "EDIT_RESTRICTED"):
                    return OPEN
                if state != "VIEW_RESTRICTED":
                    return UNREADABLE
                return folder_restriction(await self._client.folder_permissions(folder_id))
        except UNREADABLE_ERRORS:
            return UNREADABLE

    # -- spaces -----------------------------------------------------------------------------

    async def _space(self, space_id: str) -> Audience | None:
        """None when the permissions cannot be read; raises when the space is not there."""
        if space_id not in self._spaces:
            self._spaces[space_id] = await self._read_space(space_id)
        return self._spaces[space_id]

    async def _read_space(self, space_id: str) -> Audience | None:
        try:
            permissions = await self._client.space_permissions(space_id)
        except ConfluenceNotFoundError:
            raise
        except UNREADABLE_ERRORS:
            return None
        try:
            assignments = await self._client.role_assignments(space_id)
        except ConnectorPermissionError:
            return None
        except ConnectorContentError:
            assignments = []  # a site without roles
        if assignments and self._roles is None:
            try:
                self._roles = await self._client.roles()
            except UNREADABLE_ERRORS:
                return None
        audience = space_audience(permissions, assignments, self._roles or [])
        if audience.everyone and not await self._anonymous_may_enter():
            # The switch of the whole site wins over the setting of a space.
            audience = Audience(False, audience.licensed, audience.users, audience.groups)
        return audience

    async def _anonymous_may_enter(self) -> bool:
        if self._anonymous is None:
            try:
                self._anonymous = await self._client.anonymous_may_enter()
            except UNREADABLE_ERRORS:
                self._anonymous = False
        return self._anonymous

    async def still_open(self, space_ids: Iterable[str]) -> bool:
        """Whether anybody can still read all these spaces."""
        for space_id in space_ids:
            try:
                space = await self._space(space_id)
            except ConfluenceNotFoundError:
                return False
            if space is None or not space.everyone:
                return False
        return True

    # -- groups -----------------------------------------------------------------------------

    async def members(self, group_ids: Sequence[str]) -> list[GroupMembers]:
        """The groups whose people are known. A group left out keeps its stored members."""
        refs = {name: ref for name in group_ids if (ref := GroupRef.decode(name)) is not None}
        refs = {name: ref for name, ref in refs.items() if ref.cloud_id == self._client.cloud_id}
        await self._read_nodes(node for ref in refs.values() for node in ref.nodes)
        answer = []
        for name, ref in refs.items():
            accounts = await self._accounts(ref)
            if accounts is None:
                continue
            people = await self._people.active(accounts)
            readers = tuple(AccessPrincipal.user(key, people[key]) for key in sorted(people))
            answer.append(GroupMembers(group_id=name, members=readers))
        return answer

    async def _accounts(self, ref: GroupRef) -> set[str] | None:
        """Those who are in the space and in every restriction; None when that is not known."""
        try:
            space = await self._space(ref.space_id)
        except ConfluenceNotFoundError:
            return set()  # deleted, or closed to the signed-in account
        if space is None:
            return None
        accounts, complete = await self._people.of(space)
        for node in ref.nodes:
            restriction = self._nodes[node]
            if not restriction.readable:
                return set()  # nobody passes a restriction that cannot be read
            if restriction.audience is not None:
                inside, all_read = await self._people.of(restriction.audience)
                accounts &= inside
                complete = complete and all_read
        return accounts if accounts or complete else None


def _with_ids(page_ids: Sequence[str]) -> str:
    return f'type = "page" AND id in ({", ".join(page_ids)})'
