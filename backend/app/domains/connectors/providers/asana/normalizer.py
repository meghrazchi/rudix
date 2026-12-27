"""Pure functions: Asana JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.asana.client import gid_of
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "asana"
MAX_FILE_BYTES = 25 * 1024 * 1024
MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "txt": "text/plain",
    "md": "text/plain",
    "csv": "text/csv",
}
# ``public`` leaves out guests, as a public project does. ``private`` has readers of its own.
_OPEN_FIELDS = frozenset({"public", "public_with_guests"})
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def parse_time(*values: object) -> datetime:
    """The first valid time; a fixed one when there is none, so repeats stay the same."""
    for value in values:
        try:
            parsed = datetime.fromisoformat(str(value))
        except ValueError:
            continue
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return _EPOCH


def _name(value: object, fallback: str = "") -> str:
    name = value.get("name") if isinstance(value, dict) else None
    return " ".join(str(name or "").split()) or fallback


def _custom_fields(task: Mapping[str, Any]) -> dict[str, str]:
    """Filled fields by name; one with an unclear or private setting stays out."""
    found: dict[str, str] = {}
    fields = [field for field in task.get("custom_fields") or [] if isinstance(field, dict)]
    for field in sorted(fields, key=lambda field: str(field.get("gid"))):
        name, value = _name(field), str(field.get("display_value") or "").strip()
        if name and value and field.get("privacy_setting") in _OPEN_FIELDS:
            # Two fields can have the same name.
            found[name if name not in found else f"{name} ({field.get('gid')})"] = value
    return found


def task_projects(task: Mapping[str, Any]) -> list[str]:
    """Without a list of projects nobody knows who can open the task."""
    named = task.get("projects")
    return sorted(gid_of(entry) for entry in named) if isinstance(named, list) else []


def task_title(task: Mapping[str, Any]) -> str:
    return _name(task, "Untitled task")


def task_text(task: Mapping[str, Any], comments: Iterable[Mapping[str, Any]], *, cut: bool) -> str:
    """The document of a task. Names of its projects stay out: a reader may not know them all."""
    fields = {
        "Status": "Completed" if task.get("completed") is True else "Open",
        "Assignee": _name(task.get("assignee")),
        "Start": str(task.get("start_on") or ""),
        "Due": str(task.get("due_at") or task.get("due_on") or ""),
        "Note": "Only the latest comments are included." if cut else "",
    }
    custom = {
        name if name not in fields else f"{name} (custom field)": value
        for name, value in _custom_fields(task).items()
    }
    ordered = sorted(
        comments, key=lambda entry: (parse_time(entry.get("created_at")), entry["gid"])
    )
    return render_document(
        task_title(task),
        fields={**fields, **custom},
        body=str(task.get("notes") or ""),
        entries=[
            Entry(
                _name(entry.get("created_by"), "Unknown person"),
                str(entry.get("text") or ""),
                parse_time(entry.get("created_at")),
            )
            for entry in ordered
            if entry.get("resource_subtype") == "comment_added"
        ],
    )


def project_title(project: Mapping[str, Any]) -> str:
    return _name(project, "Untitled project")


def project_text(project: Mapping[str, Any]) -> str:
    """Description and latest status update of a project."""
    entries = []
    status = project.get("current_status")
    if isinstance(status, dict):
        words = [str(status.get(key) or "").strip() for key in ("title", "text")]
        entries.append(
            Entry(
                f"Status update by {_name(status.get('author'), 'an unknown person')}",
                "\n".join(filter(None, words)),
                parse_time(status.get("created_at")),
            )
        )
    return render_document(
        project_title(project),
        fields={
            "Owner": _name(project.get("owner")),
            "Start": str(project.get("start_on") or ""),
            "Due": str(project.get("due_on") or ""),
        },
        body=str(project.get("notes") or ""),
        entries=entries,
    )


def _address(entry: Mapping[str, Any]) -> str:
    link = str(entry.get("permalink_url") or "")
    if link.startswith("https://app.asana.com/") and len(link) <= 2048:
        return link
    return f"https://app.asana.com/0/0/{gid_of(entry)}"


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
    organization_id: str, project: Mapping[str, Any], text: str, access: ItemAccess
) -> NormalizedExternalItem:
    return _item(
        organization_id,
        access,
        provider_item_id=f"project:{gid_of(project)}",
        item_type=ExternalItemType.record,
        title=project_title(project)[:1024],
        source_url=_address(project),
        content_hash=hash_text(text),
        updated_at=parse_time(project.get("modified_at"), project.get("created_at")),
        mime_type="text/plain",
        metadata={"kind": "project", "archived": project.get("archived") is True},
    )


def task_item(
    organization_id: str, task: Mapping[str, Any], text: str, project_gid: str, access: ItemAccess
) -> NormalizedExternalItem:
    return _item(
        organization_id,
        access,
        provider_item_id=f"task:{gid_of(task)}",
        item_type=ExternalItemType.issue,
        title=task_title(task)[:1024],
        source_url=_address(task),
        content_hash=hash_text(text),
        updated_at=parse_time(task.get("modified_at"), task.get("created_at")),
        provider_parent_id=f"project:{project_gid}",
        mime_type="text/plain",
        metadata={"kind": "task", "completed": task.get("completed") is True},
    )


def file_mime(attachment: Mapping[str, Any]) -> str | None:
    """The type of a file that can be read, else None. Only files stored at Asana count."""
    stem, _, ending = str(attachment.get("name") or "").strip().rpartition(".")
    size = attachment.get("size")
    if attachment.get("resource_subtype") != "asana" or not stem:
        return None
    if isinstance(size, int) and not 0 < size <= MAX_FILE_BYTES:
        return None
    return MIME_TYPES.get(ending.lower())


def attachment_item(
    organization_id: str,
    attachment: Mapping[str, Any],
    parent: NormalizedExternalItem,
) -> NormalizedExternalItem | None:
    """A file with the readers of its task or project. Its content never changes at Asana."""
    mime = file_mime(attachment)
    if mime is None:
        return None
    gid = gid_of(attachment)
    return _item(
        organization_id,
        parent.access or ItemAccess.unknown(),
        provider_item_id=f"attachment:{gid}",
        item_type=ExternalItemType.attachment,
        title=str(attachment["name"]).strip()[:1024],
        source_url=parent.source_url,
        content_hash=hash_text(f"asana-attachment:{gid}:{attachment.get('size')}"),
        updated_at=parse_time(attachment.get("created_at")),
        provider_parent_id=parent.provider_item_id,
        mime_type=mime,
        metadata={"kind": "attachment"},
    )
