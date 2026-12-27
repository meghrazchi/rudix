"""Jira JSON to items and text. Pure functions: the same issue always gives the same bytes."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.jira.adf import adf_to_text, has_media
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.domains.connectors.sdk.metadata import build_metadata
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorProviderUnavailableError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER_KEY = "jira"
MAX_ATTACHMENT_BYTES = 25 * 1024 * 1024
ISSUE_PREFIX = "issue:"
ATTACHMENT_PREFIX = "attachment:"

# Fields that make the text. The search returns only the id when no field is named.
TEXT_FIELDS = [
    "summary",
    "issuetype",
    "status",
    "resolution",
    "labels",
    "components",
    "fixVersions",
    "parent",
    "issuelinks",
    "description",
    "comment",
    "project",
    "updated",
]
LIST_FIELDS = [
    *TEXT_FIELDS,
    "priority",
    "assignee",
    "reporter",
    "created",
    "duedate",
    "security",
    "issuerestriction",
    "attachment",
]

# Jira has three fixed status categories; the names of statuses are free and change often.
_STATUS = {"new": "To do", "indeterminate": "In progress", "done": "Done"}

# File types the ingestion accepts, with the type it is given.
_FILE_TYPES = {
    ".pdf": "application/pdf",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".txt": "text/plain",
    ".md": "text/plain",
    ".log": "text/plain",
    ".csv": "text/csv",
    ".json": "application/json",
}
_EXTENSIONS = {mime: ext for ext, mime in reversed(_FILE_TYPES.items())}


@dataclass(frozen=True)
class ItemContext:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None
    site_url: str


def _dict(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _dicts(value: object) -> list[dict[str, Any]]:
    return [entry for entry in value if isinstance(entry, dict)] if isinstance(value, list) else []


def _name(value: object) -> str | None:
    return str(_dict(value).get("name") or "").strip() or None


def _names(value: object) -> list[str]:
    return sorted(name for entry in _dicts(value) if (name := _name(entry)))


def parse_time(value: object) -> datetime:
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError as exc:
        raise ConnectorProviderUnavailableError("Jira left out a needed time.") from exc
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def check_issue(issue: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of an issue; an error when Jira left out one the sync cannot do without."""
    fields = _dict(issue.get("fields"))
    project = _dict(fields.get("project"))
    if (
        not str(issue.get("id") or "").isdigit()
        or not issue.get("key")
        or not project.get("id")
        or any(name not in fields for name in ("summary", "status", "updated"))
    ):
        raise ConnectorProviderUnavailableError("Jira left out a needed field of an issue.")
    return fields


def is_open_comment(comment: Mapping[str, Any]) -> bool:
    """False for a comment that only a role or group, or only service agents, can see."""
    return comment.get("visibility") is None and comment.get("jsdPublic") is not False


def _links(fields: Mapping[str, Any]) -> list[str]:
    links = set()
    for link in _dicts(fields.get("issuelinks")):
        kind = _dict(link.get("type"))
        for side, label in (("inwardIssue", "inward"), ("outwardIssue", "outward")):
            if key := _dict(link.get(side)).get("key"):
                links.add(f"{kind.get(label) or 'relates to'} {key}")
    return sorted(links)


def _category(fields: Mapping[str, Any]) -> str | None:
    return _STATUS.get(str(_dict(_dict(fields.get("status")).get("statusCategory")).get("key")))


def _labels(fields: Mapping[str, Any]) -> list[str]:
    labels = fields.get("labels")
    return sorted(str(label) for label in labels) if isinstance(labels, list) else []


def issue_title(key: object, fields: Mapping[str, Any]) -> str:
    return f"{key}: {' '.join(str(fields.get('summary') or '').split())}"[:1024]


def issue_text(issue: Mapping[str, Any], comments: Iterable[Mapping[str, Any]]) -> str:
    """The document that is embedded and hashed.

    The exact status, assignee, priority, and due date are left out on purpose: they change
    often and each change would embed the whole issue again. The status category stays, since
    "is it done" is asked often and it changes at most a few times.
    """
    fields = check_issue(issue)
    entries = [
        Entry(
            author=str(_dict(comment.get("author")).get("displayName") or "Unknown"),
            text=adf_to_text(comment.get("body")),
            created_at=parse_time(comment.get("created")),
        )
        for comment in sorted(comments, key=lambda entry: str(entry.get("id")))
        if is_open_comment(comment)
    ]
    return render_document(
        issue_title(issue["key"], fields),
        fields={
            "Key": str(issue["key"]),
            "Type": _name(fields.get("issuetype")),
            "Status": _category(fields),
            "Resolution": _name(fields.get("resolution")),
            "Labels": ", ".join(_labels(fields)),
            "Components": ", ".join(_names(fields.get("components"))),
            "Fix versions": ", ".join(_names(fields.get("fixVersions"))),
            "Parent": _dict(fields.get("parent")).get("key"),
            "Links": "; ".join(_links(fields)),
        },
        body=adf_to_text(fields.get("description")),
        entries=entries,
    )


def normalize_issue(
    issue: Mapping[str, Any],
    comments: list[dict[str, Any]],
    *,
    context: ItemContext,
    access: ItemAccess,
) -> NormalizedExternalItem:
    fields = check_issue(issue)
    key, project, status = str(issue["key"]), _dict(fields["project"]), _dict(fields["status"])
    return NormalizedExternalItem(
        organization_id=context.organization_id,
        connection_id=context.connection_id,
        external_source_id=context.external_source_id,
        provider_key=PROVIDER_KEY,
        # The id stays when an issue moves to another project; the key does not.
        provider_item_id=f"{ISSUE_PREFIX}{issue['id']}",
        item_type=ExternalItemType.issue,
        title=issue_title(key, fields),
        source_url=f"{context.site_url}/browse/{key}",
        content_hash=hash_text(issue_text(issue, comments)),
        updated_at=parse_time(fields["updated"]),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        access=access,
        acl_hash=access.digest(),
        metadata=build_metadata(
            issue_key=key,
            project_key=project.get("key"),
            project_name=project.get("name"),
            issue_type=_name(fields.get("issuetype")),
            status=status.get("name"),
            status_category=_category(fields),
            resolution=_name(fields.get("resolution")),
            priority=_name(fields.get("priority")),
            assignee=_dict(fields.get("assignee")).get("displayName"),
            reporter=_dict(fields.get("reporter")).get("displayName"),
            labels=_labels(fields) or None,
            components=_names(fields.get("components")) or None,
            parent_key=_dict(fields.get("parent")).get("key"),
            links=_links(fields) or None,
            created=fields.get("created"),
            due_date=fields.get("duedate"),
            comment_count=sum(is_open_comment(comment) for comment in comments),
        ),
    )


def file_type(attachment: Mapping[str, Any]) -> str | None:
    """The type a file is ingested as, None when it is not supported."""
    suffix = PurePosixPath(str(attachment.get("filename") or "")).suffix.lower()
    if mime := _FILE_TYPES.get(suffix):
        return mime
    mime = str(attachment.get("mimeType") or "").partition(";")[0].strip().lower()
    return mime if mime in _EXTENSIONS else None


def file_name(attachment_id: str, mime_type: str) -> str:
    return f"attachment-{attachment_id}{_EXTENSIONS[mime_type]}"


def normalize_attachments(
    issue: Mapping[str, Any],
    comments: Iterable[Mapping[str, Any]],
    *,
    context: ItemContext,
    access: ItemAccess,
) -> list[NormalizedExternalItem]:
    """The issue's files of a supported type and size, with the readers of the issue.

    A file added in a restricted comment has the readers of that comment, but Jira does not say
    which file that is. With such a comment, no file of the issue is open to anybody else.
    """
    fields = check_issue(issue)
    if any(has_media(entry.get("body")) for entry in comments if not is_open_comment(entry)):
        access = ItemAccess.unknown()
    items = []
    for attachment in _dicts(fields.get("attachment")):
        attachment_id, size = str(attachment.get("id") or ""), attachment.get("size")
        mime = file_type(attachment)
        if mime is None or not attachment_id.isdigit():
            continue
        if not isinstance(size, int) or not 0 < size <= MAX_ATTACHMENT_BYTES:
            continue
        parent = f"{ISSUE_PREFIX}{issue['id']}"
        filename = str(attachment.get("filename") or "").strip() or file_name(attachment_id, mime)
        items.append(
            NormalizedExternalItem(
                organization_id=context.organization_id,
                connection_id=context.connection_id,
                external_source_id=context.external_source_id,
                provider_key=PROVIDER_KEY,
                provider_item_id=f"{ATTACHMENT_PREFIX}{attachment_id}",
                provider_parent_id=parent,
                root_provider_item_id=parent,
                item_type=ExternalItemType.attachment,
                title=filename[:1024],
                source_url=f"{context.site_url}/browse/{issue['key']}",
                # Jira never changes a stored file; a new version is a new attachment.
                content_hash=hash_dict([attachment_id, size]),
                updated_at=parse_time(attachment.get("created")),
                sync_version=1,
                mime_type=mime,
                visibility=ExternalItemVisibility.restricted,
                access=access,
                acl_hash=access.digest(),
                metadata=build_metadata(
                    issue_key=issue["key"],
                    project_key=_dict(fields["project"]).get("key"),
                    size_bytes=size,
                ),
            )
        )
    return items
