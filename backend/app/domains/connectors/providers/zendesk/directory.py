"""Reads the people behind the groups named in item access."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from app.domains.connectors.providers.zendesk.access import (
    NO_GROUP,
    SEGMENT_PREFIX,
    TICKET_GROUP_PREFIX,
    agent_reach,
    in_segment,
    is_staff,
    person,
    reads_group,
)
from app.domains.connectors.providers.zendesk.client import (
    ZendeskClient,
    ZendeskNotFoundError,
    records,
)
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError


class Directory:
    """Staff, custom roles, and memberships, each read once per call."""

    def __init__(self, client: ZendeskClient) -> None:
        self._client = client
        self._staff: list[dict[str, Any]] = []
        self._identities: list[dict[str, Any]] = []
        self._roles: dict[object, dict[str, Any]] = {}
        self._memberships: dict[str, set[object]] = {}

    async def load_staff(self) -> None:
        params: dict[str, str | list[str]] = {"role[]": ["agent", "admin"], "include": "identities"}
        async for data in self._client.pages("/api/v2/users", params):
            self._staff.extend(user for user in records(data, "users") if is_staff(user))
            self._identities.extend(
                entry for entry in data.get("identities") or [] if isinstance(entry, dict)
            )
        if any(user.get("custom_role_id") is not None for user in self._staff):
            try:
                data = await self._client.get("/api/v2/custom_roles")
                self._roles = {role.get("id"): role for role in records(data, "custom_roles")}
            except (ConnectorPermissionError, ZendeskNotFoundError):
                # Agents with a custom role then read nothing through their role.
                self._roles = {}

    async def _group_member_ids(self, group_id: str) -> set[object]:
        if group_id not in self._memberships:
            found: set[object] = set()
            path = f"/api/v2/groups/{int(group_id)}/memberships"
            async for data in self._client.pages(path):
                found.update(row.get("user_id") for row in records(data, "group_memberships"))
            self._memberships[group_id] = found
        return self._memberships[group_id]

    async def _ticket_readers(self, name: str) -> list[dict[str, Any]]:
        public, members = True, set[object]()
        if name != NO_GROUP:
            data = await self._client.get(f"/api/v2/groups/{int(name)}")
            group = data.get("group")
            if not isinstance(group, dict) or group.get("deleted") is True:
                return []
            public = group.get("is_public") is True
            members = await self._group_member_ids(name)
        return [
            user
            for user in self._staff
            if reads_group(
                user,
                agent_reach(user, self._roles),
                member=user.get("id") in members,
                public_group=public,
            )
        ]

    async def _segment_readers(self, segment_id: str) -> list[dict[str, Any]]:
        data = await self._client.get(f"/api/v2/help_center/user_segments/{int(segment_id)}")
        segment = data.get("user_segment")
        if not isinstance(segment, dict):
            return []
        members: set[object] = set()
        for group_id in segment.get("group_ids") or []:
            members |= await self._group_member_ids(str(group_id))
        return [user for user in self._staff if in_segment(user, segment, members)]

    async def members(self, group_ids: Sequence[str]) -> list[GroupMembers]:
        """A deleted group has no members; one that cannot be read is left out."""
        result: list[GroupMembers] = []
        for group_id in group_ids:
            try:
                if group_id.startswith(TICKET_GROUP_PREFIX):
                    users = await self._ticket_readers(group_id.removeprefix(TICKET_GROUP_PREFIX))
                elif group_id.startswith(SEGMENT_PREFIX):
                    users = await self._segment_readers(group_id.removeprefix(SEGMENT_PREFIX))
                else:
                    continue
            except ZendeskNotFoundError:
                users = []
            except ConnectorPermissionError:
                continue
            people = tuple(person(user, self._identities) for user in users)
            result.append(GroupMembers(group_id=group_id, members=people))
        return result
