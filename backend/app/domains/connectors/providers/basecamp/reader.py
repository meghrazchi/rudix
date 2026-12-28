"""Reads projects, items, and comments of Basecamp.

Reading a project that the account could join, but has not joined, joins it. So nothing inside a
project is ever read unless the project list, which names only joined projects, has it. Items are
read under the address of that project, never by their number alone: the number of an item that sits
in another project by now would lead there.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.basecamp.client import BasecampClient
from app.domains.connectors.providers.basecamp.config import Settings
from app.domains.connectors.providers.basecamp.normalizer import Kind, Project, project_of
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
)

# 15, 30, 50, then 100 entries a page.
MAX_PROJECT_PAGES = 30
MAX_COMMENT_PAGES = 20
MAX_PEOPLE_PAGES = 60
NONE_OPEN = (
    "None of the chosen Basecamp projects can be read. Check that the signed-in account is on "
    "them, or choose the projects again."
)


async def open_projects(client: BasecampClient, settings: Settings) -> dict[str, Project]:
    """The chosen projects that are active and that the account is on."""
    try:
        rows, cut = await client.all_rows(settings.account, "/projects.json", MAX_PROJECT_PAGES)
    except ConnectorContentError as exc:
        raise ConnectorPermissionError(NONE_OPEN) from exc
    found = {
        project.id: project
        for row in rows
        if (project := project_of(row)) is not None and project.id in settings.projects
    }
    if cut and len(found) < len(settings.projects):
        raise ConnectorPermissionError("The Basecamp account has too many projects to read.")
    if any(project.tools is None for project in found.values()):
        # Taken for "no tools", every item of the project would be removed.
        raise ConnectorProviderUnavailableError("Basecamp did not say which tools a project has.")
    return found


def lacks_text(row: Mapping[str, Any], kind: Kind) -> bool:
    """Whether a list row is too short to render, so that the item is read by id."""
    wanted = {"Message": "content", "Document": "content", "Todo": "description"}
    name = wanted.get(kind.type, "filename")
    return name not in row or "visible_to_clients" not in row


async def read_item(
    client: BasecampClient, account: str, project: str, kind: Kind, recording: str
) -> dict[str, Any]:
    return await client.one(account, f"/buckets/{project}/{kind.path}/{recording}.json")


async def read_comments(
    client: BasecampClient, settings: Settings, project: str, row: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """The oldest ones when there are more than the pages read."""
    if not settings.include_comments or row.get("comments_count") == 0:
        return []
    path = f"/buckets/{project}/recordings/{int(row['id'])}/comments.json"
    comments, _ = await client.all_rows(settings.account, path, MAX_COMMENT_PAGES)
    return comments
