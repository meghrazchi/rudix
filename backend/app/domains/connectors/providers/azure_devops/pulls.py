"""Pull requests with what people wrote about them, one document each."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.domains.connectors.providers.azure_devops.client import AzureDevOpsClient, as_object
from app.domains.connectors.providers.azure_devops.config import ProjectRef
from app.domains.connectors.providers.azure_devops.normalizer import (
    Document,
    format_time,
    pull_request_document,
    pull_request_number,
    thread_entries,
)

# Microsoft cuts the description in a list here.
_CUT_DESCRIPTION = 400
# How a run goes through the pull requests of a repository. No list tells what changed, so a
# delta reads every open one again and then those closed since the last run.
FULL = ("all",)
DELTA = ("active", "closed")


def _segments(project: ProjectRef, repository_id: str, *more: str) -> tuple[str, ...]:
    return (project.project_id, "_apis", "git", "repositories", repository_id, *more)


async def list_pull_requests(
    client: AzureDevOpsClient,
    project: ProjectRef,
    repository_id: str,
    *,
    stage: str,
    history: datetime,
    since: datetime,
    skip: int,
    top: int,
) -> list[dict[str, Any]]:
    """One page, newest first; an empty page is the end."""
    by_closing = stage == "closed"
    return await client.get_rows(
        project.organization,
        *_segments(project, repository_id, "pullrequests"),
        params={
            "searchCriteria.status": "active" if stage == "active" else "all",
            "searchCriteria.queryTimeRangeType": "closed" if by_closing else "created",
            "searchCriteria.minTime": format_time(since if by_closing else history),
            "$top": top,
            "$skip": skip,
        },
    )


async def get_pull_request(
    client: AzureDevOpsClient, project: ProjectRef, repository_id: str, item: int
) -> dict[str, Any]:
    return as_object(
        await client.get(
            project.organization, *_segments(project, repository_id, "pullrequests", str(item))
        )
    )


async def load_document(
    client: AzureDevOpsClient, project: ProjectRef, repository_id: str, item: Mapping[str, Any]
) -> Document:
    """The document of a listed pull request. Pull requests cannot be deleted."""
    item_number = pull_request_number(item)
    if len(str(item.get("description") or "")) >= _CUT_DESCRIPTION:
        item = await get_pull_request(client, project, repository_id, item_number)
    threads = await client.get_rows(
        project.organization,
        *_segments(project, repository_id, "pullRequests", str(item_number), "threads"),
    )
    return pull_request_document(item, thread_entries(threads))
