"""The people of a domain or a workspace that a doc is shared with.

Both are answered with the members of a workspace, never with more people than that. Guests and
people a single doc is shared with are no members. Coda groups have no member list in the API, so
they are left out and open nothing.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.domains.connectors.providers.coda.access import person
from app.domains.connectors.providers.coda.client import (
    CodaClient,
    CodaMissingError,
    CodaRefusedError,
)
from app.domains.connectors.providers.coda.config import WORKSPACE_PATTERN
from app.domains.connectors.schemas.access import AccessPrincipal, GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

Members = list[AccessPrincipal]


async def read_members(
    client: CodaClient, group_ids: Sequence[str], workspace_id: str
) -> list[GroupMembers]:
    known: dict[str, Members | None] = {}
    result = []
    for group_id in group_ids:
        kind, _, value = group_id.partition(":")
        if kind == "workspace" and re.fullmatch(WORKSPACE_PATTERN, value):
            workspace = value
        elif kind == "domain" and value:
            workspace = workspace_id
        else:
            continue
        if workspace not in known:
            known[workspace] = await _of_workspace(client, workspace)
        members = known[workspace]
        if members is None:
            continue
        if kind == "domain":
            members = [m for m in members if (m.email or "").rpartition("@")[2] == value]
        result.append(GroupMembers(group_id=group_id, members=tuple(members)))
    return result


async def _of_workspace(client: CodaClient, workspace_id: str) -> Members | None:
    """None when the token may not see them: the stored members stay until they are too old."""
    try:
        entries = await client.every(f"workspaces/{workspace_id}/users", {})
    except CodaMissingError:
        return []
    except (ConnectorPermissionError, CodaRefusedError):
        return None
    return [found for entry in entries if (found := person(entry.get("email"))) is not None]
