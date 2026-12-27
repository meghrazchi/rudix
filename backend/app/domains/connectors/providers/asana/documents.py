"""The calls that complete a project or task: comments and files."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.domains.connectors.providers.asana.client import AsanaClient, AsanaNotFoundError, gid_of
from app.domains.connectors.providers.asana.normalizer import task_text

# 100 entries a page.
MAX_COMMENT_PAGES = 10
MAX_ATTACHMENT_PAGES = 10
# Only what is used: Asana also limits the cost of answers, which grows with their fields.
PROJECT_FIELDS = (
    "archived,created_at,current_status.author.name,current_status.created_at,"
    "current_status.text,current_status.title,due_on,modified_at,name,notes,owner.name,"
    "permalink_url,privacy_setting,start_on,workspace"
)
TASK_FIELDS = (
    "assignee.name,completed,created_at,custom_fields.display_value,custom_fields.name,"
    "custom_fields.privacy_setting,due_at,due_on,modified_at,name,notes,permalink_url,projects,"
    "resource_subtype,start_on"
)
_COMMENT_FIELDS = "created_at,created_by.name,resource_subtype,text"
_ATTACHMENT_FIELDS = "created_at,name,resource_subtype,size"


async def get_project(client: AsanaClient, gid: str) -> dict[str, Any]:
    return await client.get(f"/projects/{gid}", fields=PROJECT_FIELDS)


async def get_task(client: AsanaClient, gid: str) -> dict[str, Any]:
    return await client.get(f"/tasks/{gid}", fields=TASK_FIELDS)


async def load_task_text(client: AsanaClient, task: Mapping[str, Any]) -> str:
    """Newest comments first, so that a cut leaves out the oldest."""
    comments, cut = await client.get_all(
        f"/tasks/{gid_of(task)}/stories",
        {"resource_subtype": "comment_added", "sort_ascending": "false"},
        fields=_COMMENT_FIELDS,
        max_pages=MAX_COMMENT_PAGES,
    )
    return task_text(task, comments, cut=cut)


async def list_attachments(client: AsanaClient, parent_gid: str) -> list[dict[str, Any]]:
    found, _ = await client.get_all(
        "/attachments",
        {"parent": parent_gid},
        fields=_ATTACHMENT_FIELDS,
        max_pages=MAX_ATTACHMENT_PAGES,
    )
    return found


async def is_task_gone(client: AsanaClient, gid: str) -> bool:
    """A failed call for comments or files alone proves nothing, so the task is asked again."""
    try:
        await client.get(f"/tasks/{gid}", fields="resource_subtype")
    except AsanaNotFoundError:
        return True
    return False
