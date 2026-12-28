"""Pure functions: Wrike JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

import httpx

from app.domains.connectors.providers.wrike.access import Folder, ids
from app.domains.connectors.providers.wrike.config import HOSTS, is_id
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "wrike"
MAX_FILE_BYTES = 25 * 1024 * 1024
MAX_TEXT_CHARS = 1_000_000
MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
}
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def parse_time(*values: object) -> datetime:
    """The first valid time; a fixed one when there is none, so repeats stay the same."""
    for value in values:
        try:
            parsed = datetime.fromisoformat(str(value))
            parsed = parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
            return parsed.astimezone(UTC)
        except (ValueError, OverflowError):
            continue
    return _EPOCH


def _encodable(text: str) -> str:
    """JSON allows halves of a character, which cannot be stored or hashed."""
    return text.encode("utf-8", "replace").decode("utf-8")


def _title(value: object, fallback: str) -> str:
    return " ".join(_encodable(str(value or "")).split())[:1024].strip() or fallback


def _link(value: object, host: str, item_id: str) -> str:
    """Wrike's own link when it leads to Wrike, else one built from the id."""
    link = _encodable(str(value or ""))
    try:
        url = httpx.URL(link)
    except httpx.InvalidURL:
        url = httpx.URL("")
    if url.scheme == "https" and url.host in HOSTS and not url.userinfo and len(link) <= 2048:
        return link
    return str(httpx.URL(f"https://{host}/open.htm", params={"id": item_id}))


def project_text(folder: Folder, names: Mapping[str, str]) -> str:
    project = folder.project or {}
    owners = [names.get(owner, "") for owner in ids(project.get("ownerIds"))]
    text = render_document(
        _title(folder.title, "Untitled project"),
        fields={
            "Status": str(project.get("status") or ""),
            "Owners": ", ".join(sorted(filter(None, owners))),
            "Start": str(project.get("startDate") or ""),
            "End": str(project.get("endDate") or ""),
        },
        body=folder.description[:MAX_TEXT_CHARS],
    )
    return _encodable(text)


def task_text(
    task: Mapping[str, Any], comments: Iterable[Mapping[str, Any]], names: Mapping[str, str]
) -> str:
    """The document of a task. Names of its folders stay out: a reader may not know them."""
    dates = task.get("dates") if isinstance(task.get("dates"), dict) else {}
    assignees = [names.get(entry, "") for entry in ids(task.get("responsibleIds"))]
    ordered = sorted(comments, key=lambda c: (parse_time(c.get("createdDate")), str(c.get("id"))))
    text = render_document(
        _title(task.get("title"), "Untitled task"),
        fields={
            "Status": str(task.get("status") or ""),
            "Importance": str(task.get("importance") or ""),
            "Assignees": ", ".join(sorted(filter(None, assignees))),
            "Start": str((dates or {}).get("start") or ""),
            "Due": str((dates or {}).get("due") or ""),
        },
        body=str(task.get("description") or "")[:MAX_TEXT_CHARS],
        entries=[
            Entry(
                names.get(str(comment.get("authorId")), "") or "Unknown person",
                str(comment.get("text") or "")[:MAX_TEXT_CHARS],
                parse_time(comment.get("createdDate")),
            )
            for comment in ordered
        ],
    )
    return _encodable(text)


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


def project_item(
    organization_id: str, host: str, folder: Folder, text: str, access: ItemAccess
) -> NormalizedExternalItem:
    digest = hash_text(text)
    return _item(
        organization_id,
        access,
        provider_item_id=f"project:{folder.id}",
        item_type=ExternalItemType.record,
        title=_title(folder.title, "Untitled project"),
        source_url=_link(folder.permalink, host, folder.id),
        content_hash=digest,
        updated_at=parse_time(folder.updated),
        mime_type="text/plain",
        metadata={"kind": "project", "text_sha": digest},
    )


def task_item(
    organization_id: str,
    host: str,
    task: Mapping[str, Any],
    text: str,
    parent_id: str | None,
    access: ItemAccess,
) -> NormalizedExternalItem:
    digest = hash_text(text)
    return _item(
        organization_id,
        access,
        provider_item_id=f"task:{task['id']}",
        item_type=ExternalItemType.issue,
        title=_title(task.get("title"), "Untitled task"),
        source_url=_link(task.get("permalink"), host, str(task["id"])),
        content_hash=digest,
        updated_at=parse_time(task.get("updatedDate"), task.get("createdDate")),
        provider_parent_id=f"project:{parent_id}" if parent_id else None,
        mime_type="text/plain",
        metadata={"kind": "task", "text_sha": digest},
    )


def file_mime(attachment: Mapping[str, Any]) -> str | None:
    """The type of a file that can be read, else None. Only files stored at Wrike count."""
    stem, _, ending = str(attachment.get("name") or "").strip().rpartition(".")
    size = attachment.get("size")
    if attachment.get("type") != "Wrike" or not stem or not is_id(attachment.get("id")):
        return None
    if isinstance(size, int) and not 0 < size <= MAX_FILE_BYTES:
        return None
    current = attachment.get("currentAttachmentId")
    if current is not None and current != attachment.get("id"):
        return None
    return MIME_TYPES.get(ending.lower())


def attachment_item(
    organization_id: str, attachment: Mapping[str, Any], parent: NormalizedExternalItem
) -> NormalizedExternalItem | None:
    """A file with the readers of its task or project. A new version has a new id."""
    mime = file_mime(attachment)
    if mime is None:
        return None
    attachment_id = attachment["id"]
    return _item(
        organization_id,
        parent.access or ItemAccess.unknown(),
        provider_item_id=f"attachment:{attachment_id}",
        item_type=ExternalItemType.attachment,
        title=_title(attachment.get("name"), "File"),
        source_url=parent.source_url,
        content_hash=hash_text(f"wrike-attachment:{attachment_id}:{attachment.get('size')}"),
        updated_at=parse_time(attachment.get("createdDate")),
        provider_parent_id=parent.provider_item_id,
        mime_type=mime,
        metadata={"kind": "attachment"},
    )
