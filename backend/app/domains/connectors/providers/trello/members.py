"""The people of a Workspace group."""

from __future__ import annotations

from collections.abc import Sequence

from app.domains.connectors.providers.trello.access import workspace_of, workspace_people
from app.domains.connectors.providers.trello.client import TrelloClient, TrelloNotFoundError
from app.domains.connectors.schemas.access import GroupMembers
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError


async def read_members(client: TrelloClient, group_ids: Sequence[str]) -> list[GroupMembers]:
    found = []
    for group_id in group_ids:
        workspace = workspace_of(group_id)
        if workspace is None:
            continue
        try:
            rows = await client.rows(f"/organizations/{workspace}/memberships", filter="all")
        except TrelloNotFoundError:
            rows = []
        except ConnectorPermissionError:
            # Cannot be read: left out, so that the base forgets old members after a while.
            continue
        found.append(GroupMembers(group_id=group_id, members=tuple(workspace_people(rows))))
    return found
