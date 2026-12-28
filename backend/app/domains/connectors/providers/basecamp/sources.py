"""The projects an admin can choose, over every Basecamp account of the sign-in."""

from __future__ import annotations

from app.domains.connectors.providers.basecamp.client import (
    API_URL,
    AUTHORIZATION_URL,
    BasecampClient,
    is_api_address,
)
from app.domains.connectors.providers.basecamp.normalizer import project_of
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    SourcePage,
)


async def accounts(client: BasecampClient) -> dict[str, str]:
    """Id and name of each Basecamp account of the person who signed in."""
    answer, _ = await client.get(AUTHORIZATION_URL)
    rows = answer.get("accounts") if isinstance(answer, dict) else None
    if not isinstance(rows, list):
        raise ConnectorProviderUnavailableError("Basecamp sent an unreadable list of accounts.")
    return {
        str(row["id"]): str(row.get("name") or row["id"])
        for row in rows
        if isinstance(row, dict) and row.get("product") == "bc3" and type(row.get("id")) is int
    }


async def list_sources(
    client: BasecampClient, *, query: str | None, cursor: str | None
) -> SourcePage:
    """One page of one account. The cursor is ``<account id>|<address of the next page>``."""
    names = await accounts(client)
    ids = sorted(names, key=int)
    if not ids:
        raise ConnectorPermissionError("The sign-in has no Basecamp account.")
    account, _, url = (cursor or f"{ids[0]}|").partition("|")
    if account not in names or (url and not is_api_address(url, account)):
        return SourcePage()
    try:
        rows, following = await client.rows(account, url or f"{API_URL}/{account}/projects.json")
    except (ConnectorContentError, ConnectorPermissionError):
        # An account that hands out nothing, such as an ended trial.
        rows, following = [], ""
    wanted = (query or "").strip().lower()
    sources = []
    for row in rows:
        project = project_of(row)
        if project is None or wanted not in project.name.lower():
            continue
        label = f"{project.name} ({names[account]})" if len(ids) > 1 else project.name
        sources.append(
            ExternalSource(
                provider_source_id=f"{account}/{project.id}",
                name=label[:255],
                source_type="project",
            )
        )
    later = ids[ids.index(account) + 1 :]
    if following:
        return SourcePage(sources=sources, next_cursor=f"{account}|{following}")
    return SourcePage(sources=sources, next_cursor=f"{later[0]}|" if later else None)
