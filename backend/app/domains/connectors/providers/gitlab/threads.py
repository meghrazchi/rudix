"""Issues and merge requests with their comments, one document each."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.gitlab.client import (
    GitLabClient,
    GitLabNotFoundError,
    project_path,
)
from app.domains.connectors.providers.gitlab.normalizer import (
    Document,
    ThreadKind,
    thread_document,
    thread_number,
)
from app.domains.connectors.providers.gitlab.project import Project

MAX_COMMENT_PAGES = 10  # of 100 entries


async def get_thread(
    client: GitLabClient, kind: ThreadKind, project_id: str, number: int
) -> dict[str, Any]:
    return await client.get_object(project_path(project_id, kind.listing, str(number)))


async def load_document(
    client: GitLabClient, kind: ThreadKind, project: Project, thread: Mapping[str, Any]
) -> Document:
    notes: list[dict[str, Any]] = []
    cut = False
    if thread.get("user_notes_count") != 0:
        notes, cut = await client.get_all(
            project_path(project.id, kind.listing, str(thread_number(thread)), "notes"),
            {"activity_filter": "only_comments", "order_by": "created_at", "sort": "asc"},
            max_pages=MAX_COMMENT_PAGES,
        )
    return thread_document(kind, project, thread, notes, cut=cut)


async def load_listed(
    client: GitLabClient, kind: ThreadKind, project: Project, thread: Mapping[str, Any]
) -> Document | None:
    """The document of a listed entry; None when it was removed in the meantime.

    A failed comment call alone proves nothing, so the entry itself is asked again.
    """
    try:
        return await load_document(client, kind, project, thread)
    except GitLabNotFoundError:
        try:
            await get_thread(client, kind, project.id, thread_number(thread))
        except GitLabNotFoundError:
            return None
        raise
