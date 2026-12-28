"""What an admin can choose from: the projects of every organization of the signed-in person."""

from __future__ import annotations

import re

from app.domains.connectors.providers.azure_devops.client import (
    AzureDevOpsClient,
    as_rows,
)
from app.domains.connectors.providers.azure_devops.config import guid, is_organization
from app.domains.connectors.providers.azure_devops.normalizer import project_url
from app.domains.connectors.sdk.models import ExternalSource
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    SourcePage,
)

MAX_PER_PAGE = 100
_CURSOR = re.compile(r"([a-z0-9-]+):([0-9]{1,6})")


async def organizations(client: AzureDevOpsClient) -> list[str]:
    profile = await client.get_account("_apis", "profile", "profiles", "me")
    member = guid(profile.get("id"))
    if member is None:
        raise ConnectorContentError("Azure DevOps sent a profile without its id")
    data = await client.get_account("_apis", "accounts", params={"memberId": member})
    names = [row.get("accountName") for row in as_rows(data.get("value"))]
    return sorted({str(name).lower() for name in names if is_organization(name)})


async def discover(
    client: AzureDevOpsClient, *, query: str | None, cursor: str | None, page_size: int
) -> SourcePage:
    """The cursor is ``<organization>:<projects to skip>``. ``query`` filters each page by name,
    so a page may be empty although more follow."""
    names = await organizations(client)
    if not names:
        return SourcePage()
    organization, skip = names[0], 0
    if cursor:
        match = _CURSOR.fullmatch(cursor)
        if match is None or match[1] not in names:
            raise ConnectorContentError("Azure DevOps source cursor is not valid")
        organization, skip = match[1], int(match[2])
    top = max(1, min(page_size, MAX_PER_PAGE))
    try:
        rows = await client.get_rows(
            organization, "_apis", "projects", params={"$top": top, "$skip": skip}
        )
    except (ConnectorPermissionError, ConnectorAuthError):
        # The token works, but this organization belongs to another directory or refuses apps.
        rows = []
    following = [name for name in names if name > organization]
    next_cursor = None
    if len(rows) >= top:
        next_cursor = f"{organization}:{skip + len(rows)}"
    elif following:
        next_cursor = f"{following[0]}:0"
    wanted = (query or "").strip().casefold()
    sources = []
    for row in rows:
        project_id, name = guid(row.get("id")), str(row.get("name") or "").strip()
        shown = f"{organization} / {name}"
        if project_id and name and wanted in shown.casefold():
            sources.append(
                ExternalSource(
                    provider_source_id=f"{organization}/{project_id}",
                    name=shown,
                    source_type="project",
                    url=project_url(organization, name),
                    metadata={"visibility": str(row.get("visibility") or "unknown")},
                )
            )
    return SourcePage(sources=sources, next_cursor=next_cursor)
