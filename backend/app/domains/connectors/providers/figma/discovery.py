"""What an administrator can choose: a team and its folders.

Figma has no call that lists the teams of an account, so the link of a team page pasted into
the search box names the team. Teams chosen before are listed again without it.
"""

from __future__ import annotations

from typing import Any

from app.domains.connectors.providers.figma.client import (
    FigmaClient,
    FigmaNotFoundError,
    rows,
)
from app.domains.connectors.providers.figma.config import (
    Source,
    chosen_sources,
    is_figma_id,
    team_of_link,
)
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

HINT = "Paste the link of your Figma team page into the search box"


def _hint() -> ExternalSource:
    return ExternalSource(
        provider_source_id="hint", name=HINT, source_type="hint", metadata={"selectable": False}
    )


async def _team(client: FigmaClient, team_id: str) -> list[ExternalSource]:
    try:
        data = await client.get(f"/v2/teams/{team_id}/folders")
    except (ConnectorPermissionError, FigmaNotFoundError) as exc:
        raise ConnectorPermissionError(
            "This Figma account cannot open that team. Check the link or sign in with an "
            "account that belongs to the team."
        ) from exc
    team = Source(team_id)
    name = str(data.get("name") or "").strip() or f"Team {team_id}"
    found = [
        ExternalSource(
            provider_source_id=team.key,
            name=f"{name} (whole team)",
            source_type="team",
            url=f"https://www.figma.com/files/team/{team_id}",
        )
    ]
    for row in rows(data, "folders"):
        folder_id = row.get("id")
        if is_figma_id(folder_id):
            found.append(
                ExternalSource(
                    provider_source_id=Source(team_id, str(folder_id)).key,
                    name=str(row.get("name") or "").strip() or f"Folder {folder_id}",
                    source_type="folder",
                    url=f"https://www.figma.com/files/project/{folder_id}",
                    parent_provider_source_id=team.key,
                )
            )
    return found


async def find_sources(
    client: FigmaClient, credential: dict[str, Any], query: str | None
) -> list[ExternalSource]:
    text = (query or "").strip()
    if team_id := team_of_link(text):
        return await _team(client, team_id)
    teams = list(dict.fromkeys(source.team_id for source in chosen_sources(credential)))
    found = [source for team_id in teams for source in await _team(client, team_id)]
    if not found:
        return [_hint()]
    return [source for source in found if text.casefold() in source.name.casefold()]
