"""Work items with their comments, one document each."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from app.domains.connectors.providers.azure_devops.client import (
    COMMENTS_VERSION,
    AzureDevOpsClient,
    AzureNotFoundError,
    as_object,
    as_rows,
)
from app.domains.connectors.providers.azure_devops.config import ProjectRef, number
from app.domains.connectors.providers.azure_devops.normalizer import (
    Document,
    comment_entries,
    format_time,
    work_item_document,
)
from app.domains.connectors.services.provider_adapter import (
    ConnectorContentError,
    ConnectorPermissionError,
)

COMMENTS_PER_PAGE = 200
MAX_COMMENT_PAGES = 5
MAX_TRACKED_DELETED = 5000


def changed_query(*, after: int, since: datetime) -> str:
    """The only query the connector sends: a number and a time go in, both made here."""
    return (
        "SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
        f"AND [System.Id] > {int(after)} "
        f"AND [System.ChangedDate] >= '{format_time(since)}' ORDER BY [System.Id] ASC"
    )


async def changed_ids(
    client: AzureDevOpsClient, project: ProjectRef, *, after: int, since: datetime, top: int
) -> list[int]:
    """Numbers above ``after`` in rising order; an empty list is the end."""
    found = await client.query_work_items(project, changed_query(after=after, since=since), top=top)
    ids = [number(value) for value in found]
    checked = [value for value in ids if value is not None]
    # A list that is not in order would skip items or never end.
    if len(checked) != len(ids) or checked != sorted({*checked}) or min(checked, default=0) < 0:
        raise ConnectorContentError("Azure DevOps sent work items in an unexpected order")
    if checked and checked[0] <= after:
        raise ConnectorContentError("Azure DevOps repeats the list of work items")
    return checked


async def _comments(
    client: AzureDevOpsClient, project: ProjectRef, item: int
) -> tuple[list[dict[str, Any]], bool]:
    """The oldest comments, and True when there are more."""
    found: list[dict[str, Any]] = []
    token = ""
    for _ in range(MAX_COMMENT_PAGES):
        params: dict[str, str | int] = {
            "api-version": COMMENTS_VERSION,
            "$top": COMMENTS_PER_PAGE,
            "order": "asc",
        }
        if token:
            params["continuationToken"] = token
        data = as_object(
            await client.get(
                project.organization,
                project.project_id,
                *("_apis", "wit", "workItems", str(item), "comments"),
                params=params,
            )
        )
        found += as_rows(data.get("comments"))
        following = str(data.get("continuationToken") or "")
        if not following:
            return found, False
        if following == token:
            raise ConnectorContentError("Azure DevOps repeats a page of comments")
        token = following
    return found, True


async def load_document(
    client: AzureDevOpsClient, project: ProjectRef, item: Mapping[str, Any]
) -> Document | None:
    """The document of a listed work item; None when it was removed in the meantime."""
    item_number = number(item.get("id"))
    fields = item.get("fields")
    if item_number is None or not isinstance(fields, dict):
        raise ConnectorContentError("Azure DevOps sent a work item without its fields")
    comments: list[dict[str, Any]] = []
    cut = False
    if fields.get("System.CommentCount") != 0:
        try:
            comments, cut = await _comments(client, project, item_number)
        except AzureNotFoundError:
            # A failed call for comments alone proves nothing, so the item is asked for again.
            if await client.read_work_items(project, [item_number]):
                raise
            return None
    return work_item_document(project, item, comment_entries(comments), cut=cut)


async def deleted_ids(client: AzureDevOpsClient, project: ProjectRef) -> list[int] | None:
    """Numbers in the recycle bin; None when they cannot be read or are too many to follow."""
    try:
        data = await client.get(
            project.organization, project.project_id, "_apis", "wit", "recyclebin"
        )
    except ConnectorPermissionError:
        return None
    # The reference shows a bare list; other lists of the service come inside ``value``.
    rows = as_rows(data.get("value") if isinstance(data, dict) else data)
    ids = {found for row in rows if (found := number(row.get("id"))) is not None}
    return sorted(ids) if len(ids) <= MAX_TRACKED_DELETED else None
