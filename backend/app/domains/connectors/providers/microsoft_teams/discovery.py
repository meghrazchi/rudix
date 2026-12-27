"""What an admin can choose from: the signed-in person's teams and their standard channels."""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.microsoft_teams.client import GRAPH_BASE, GraphSession
from app.domains.connectors.providers.microsoft_teams.config import TEAM_ID, parse_channel
from app.domains.connectors.providers.microsoft_teams.threads import is_standard
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError, SourcePage

# One call per team; keeps a page fast and inside the limits.
_TEAMS_PER_PAGE = 10


async def _team_sources(graph: GraphSession, team: dict[str, Any]) -> list[ExternalSource]:
    team_id = str(team["id"]).lower()
    team_name = str(team.get("displayName") or "").strip() or "Unnamed team"
    sources = [
        ExternalSource(
            provider_source_id=team_id,
            name=team_name,
            source_type="team",
            metadata={"selectable": False, "archived": bool(team.get("isArchived"))},
        )
    ]
    url = f"{GRAPH_BASE}/teams/{team_id}/channels?$select=id,displayName,membershipType"
    for row in await graph.all_rows(url, within=(team_id,)):
        channel = parse_channel(f"{team_id}/{row.get('id')}")
        if channel is None or not is_standard(row):
            continue
        sources.append(
            ExternalSource(
                provider_source_id=channel.key,
                name=str(row.get("displayName") or "").strip() or "Unnamed channel",
                source_type="channel",
                parent_provider_source_id=team_id,
                metadata={"selectable": True, "team_name": team_name},
            )
        )
    return sources


def _matching(sources: list[ExternalSource], query: str) -> list[ExternalSource]:
    team, channels = sources[0], sources[1:]
    if query in team.name.casefold():
        return sources
    found = [channel for channel in channels if query in channel.name.casefold()]
    return [team, *found] if found else []


async def discover(
    graph: GraphSession, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """Teams in id order, each followed by its channels. The cursor is the last team's id."""
    teams = {
        str(row.get("id") or "").lower(): row
        for row in await graph.all_rows(f"{GRAPH_BASE}/me/joinedTeams", within=("joinedTeams",))
    }
    waiting = sorted(key for key in teams if TEAM_ID.fullmatch(key) and key > (cursor or ""))
    batch = waiting[: max(1, min(page_size, _TEAMS_PER_PAGE))]
    wanted = (query or "").strip().casefold()
    sources: list[ExternalSource] = []
    for team_id in batch:
        try:
            sources.extend(_matching(await _team_sources(graph, teams[team_id]), wanted))
        except ConnectorPermissionError:
            continue  # Left or deleted a moment ago: nothing to choose there.
    return SourcePage(sources=sources, next_cursor=batch[-1] if len(waiting) > len(batch) else None)
