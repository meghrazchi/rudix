"""Pure functions: ClickUp JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.clickup.config import is_id
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "clickup"
MAX_FILE_BYTES = 25 * 1024 * 1024
MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def parse_time(*values: object) -> datetime:
    """ClickUp's milliseconds; a fixed time when there is none, so repeats stay the same."""
    for value in values:
        try:
            return datetime.fromtimestamp(int(str(value)) / 1000, tz=UTC)
        except (ValueError, OverflowError, OSError):
            continue
    return _EPOCH


def _line(value: object) -> str:
    return " ".join(str(value or "").split())


def _person(value: object) -> str:
    return _line(value.get("username")) if isinstance(value, dict) else ""


def _day(value: object) -> str:
    moment = parse_time(value)
    return "" if moment == _EPOCH else moment.strftime("%Y-%m-%d")


def title_of(row: Mapping[str, Any], fallback: str) -> str:
    return (_line(row.get("name")) or fallback)[:1024]


def task_text(task: Mapping[str, Any], comments: Iterable[Mapping[str, Any]], *, cut: bool) -> str:
    """The document of a task. Names of its Space, Folder, and List stay out, and so do custom
    fields: a reader of one task may not see them."""
    status = task.get("status")
    assignees = sorted(filter(None, map(_person, task.get("assignees") or [])))
    tags = sorted(_line(tag.get("name")) for tag in task.get("tags") or [] if isinstance(tag, dict))
    return render_document(
        title_of(task, "Untitled task"),
        fields={
            "Status": _line(status.get("status")) if isinstance(status, dict) else "",
            "Assignees": ", ".join(assignees),
            "Tags": ", ".join(filter(None, tags)),
            "Start": _day(task.get("start_date")),
            "Due": _day(task.get("due_date")),
            "Note": "Only the latest comments are included." if cut else "",
        },
        body=str(
            task.get("markdown_description")
            or task.get("text_content")
            or task.get("description")
            or ""
        ),
        entries=[
            Entry(
                _person(comment.get("user")) or "Unknown person",
                str(comment.get("comment_text") or ""),
                parse_time(comment.get("date")),
            )
            for comment in sorted(
                comments, key=lambda c: (parse_time(c.get("date")), str(c.get("id")))
            )
        ],
    )


def page_text(page: Mapping[str, Any]) -> str:
    return render_document(
        title_of(page, "Untitled page"),
        fields={"Subtitle": _line(page.get("sub_title"))},
        body=str(page.get("content") or ""),
    )


def _item(organization_id: str, access: ItemAccess, **values: Any) -> NormalizedExternalItem:
    return NormalizedExternalItem(
        organization_id=UUID(organization_id),
        provider_key=PROVIDER,
        sync_version=1,
        visibility=ExternalItemVisibility.restricted,
        access=access,
        acl_hash=access.digest(),
        **values,
    )


def _task_url(task: Mapping[str, Any]) -> str:
    link = str(task.get("url") or "")
    if link.startswith("https://app.clickup.com/") and len(link) <= 2048:
        return link
    return f"https://app.clickup.com/t/{task['id']}"


def task_item(
    organization_id: str, task: Mapping[str, Any], text: str, access: ItemAccess
) -> NormalizedExternalItem:
    return _item(
        organization_id,
        access,
        provider_item_id=f"task:{task['id']}",
        item_type=ExternalItemType.issue,
        title=title_of(task, "Untitled task"),
        source_url=_task_url(task),
        content_hash=hash_text(text),
        updated_at=parse_time(task.get("date_updated"), task.get("date_created")),
        mime_type="text/plain",
        metadata={"kind": "task", "closed": bool(task.get("date_closed"))},
    )


def file_mime(attachment: Mapping[str, Any]) -> str | None:
    """The type of a file that can be read, else None."""
    stem, _, ending = _line(attachment.get("title")).rpartition(".")
    size = attachment.get("size")
    if attachment.get("deleted") or attachment.get("hidden") or not stem:
        return None
    if not is_id(attachment.get("id")) or (type(size) is int and not 0 < size <= MAX_FILE_BYTES):
        return None
    return MIME_TYPES.get(ending.lower())


def file_item(
    organization_id: str,
    task: Mapping[str, Any],
    attachment: Mapping[str, Any],
    access: ItemAccess,
) -> NormalizedExternalItem | None:
    mime = file_mime(attachment)
    if mime is None:
        return None
    material = f"clickup-file:{attachment['id']}:{attachment.get('size')}:{attachment.get('date')}"
    return _item(
        organization_id,
        access,
        provider_item_id=f"file:{task['id']}:{attachment['id']}",
        item_type=ExternalItemType.attachment,
        title=_line(attachment.get("title"))[:1024],
        source_url=_task_url(task),
        content_hash=hash_text(material),
        updated_at=parse_time(attachment.get("date")),
        provider_parent_id=f"task:{task['id']}",
        mime_type=mime,
        metadata={"kind": "attachment"},
    )


def page_item(
    organization_id: str, workspace: str, doc_id: str, page: Mapping[str, Any], text: str
) -> NormalizedExternalItem:
    """ClickUp does not say who may open a Doc, so its pages are closed."""
    return _item(
        organization_id,
        ItemAccess.unknown(),
        provider_item_id=f"page:{doc_id}:{page['id']}",
        item_type=ExternalItemType.wiki_page,
        title=title_of(page, "Untitled page"),
        source_url=f"https://app.clickup.com/{workspace}/v/dc/{doc_id}/{page['id']}",
        content_hash=hash_text(text),
        updated_at=parse_time(
            page.get("date_edited"), page.get("date_updated"), page.get("date_created")
        ),
        mime_type="text/plain",
        metadata={"kind": "doc_page"},
    )
