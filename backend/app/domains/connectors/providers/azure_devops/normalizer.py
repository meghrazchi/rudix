"""Pure functions: Azure DevOps JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, unquote
from uuid import UUID

from app.domains.connectors.providers.azure_devops.access import item_access
from app.domains.connectors.providers.azure_devops.config import ProjectRef, number
from app.domains.connectors.providers.azure_devops.html_text import (
    html_to_text,
    without_comments,
)
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "azure_devops"
_WEB = "https://dev.azure.com"
_LONG_FIELDS = (
    ("System.Description", None),
    ("Microsoft.VSTS.TCM.ReproSteps", "Steps to reproduce"),
    ("Microsoft.VSTS.TCM.SystemInfo", "System info"),
    ("Microsoft.VSTS.Common.AcceptanceCriteria", "Acceptance criteria"),
    ("Microsoft.VSTS.Common.Resolution", "Resolution"),
)
_CUT = "Only the first comments are included."


@dataclass(frozen=True)
class Project:
    """What a run keeps about a project."""

    ref: ProjectRef
    name: str
    access: str

    @property
    def url(self) -> str:
        return project_url(self.ref.organization, self.name)


@dataclass(frozen=True)
class Document:
    text: str
    title: str
    updated_at: datetime


def project_url(organization: str, name: str) -> str:
    return f"{_WEB}/{organization}/{quote(name, safe='')}"


def parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ConnectorContentError("Azure DevOps sent an entry without a valid time") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def person(value: Any) -> str:
    """The shown name. Addresses stay out of the text."""
    name = value.get("displayName") if isinstance(value, dict) else None
    return str(name or "Unknown").strip() or "Unknown"


def _rich_text(value: Any, form: Any) -> str:
    text = str(value or "")
    return without_comments(text) if form == "markdown" else html_to_text(text)


# -- work items ----------------------------------------------------------------------------------


def work_item_id(ref: ProjectRef, item: int) -> str:
    return f"workitem:{ref.key}:{item}"


def comment_entries(comments: Iterable[Mapping[str, Any]]) -> list[Entry]:
    """Comments of a work item, oldest first; the number decides between equal times."""
    found: list[tuple[datetime, int, Entry]] = []
    for comment in comments:
        text = _rich_text(comment.get("text"), comment.get("format"))
        if comment.get("isDeleted") is True or not text:
            continue
        when = parse_time(comment.get("createdDate"))
        # The reference names the field ``id``, its examples ``commentId``.
        order = number(comment.get("id")) or number(comment.get("commentId")) or 0
        found.append((when, order, Entry(person(comment.get("createdBy")), text, when)))
    return [entry for _, _, entry in sorted(found, key=lambda row: row[:2])]


def work_item_document(
    ref: ProjectRef, item: Mapping[str, Any], entries: Iterable[Entry], *, cut: bool
) -> Document:
    """``item`` as the API returns it, with all fields."""
    fields = item.get("fields")
    item_number = number(item.get("id"))
    if not isinstance(fields, dict) or item_number is None:
        raise ConnectorContentError("Azure DevOps sent a work item without its fields")
    forms = item.get("multilineFieldsFormat")
    forms = forms if isinstance(forms, dict) else {}
    parts: list[str] = []
    for name, label in _LONG_FIELDS:
        text = _rich_text(fields.get(name), str(forms.get(name) or "").lower())
        if text:
            parts.append(f"{label}:\n{text}" if label else text)
    team_project = str(fields.get("System.TeamProject") or "")
    parent = number(fields.get("System.Parent"))
    assigned = fields.get("System.AssignedTo")
    title = f"{str(fields.get('System.Title') or 'Untitled')[:1000]} (#{item_number})"
    text = render_document(
        title,
        fields={
            "Type": str(fields.get("System.WorkItemType") or "Work item"),
            "Project": team_project,
            "Area": str(fields.get("System.AreaPath") or ""),
            "State": str(fields.get("System.State") or ""),
            "Tags": str(fields.get("System.Tags") or ""),
            "Author": person(fields.get("System.CreatedBy")),
            "Assigned to": person(assigned) if assigned else None,
            "Created": parse_time(fields.get("System.CreatedDate")).strftime("%Y-%m-%d"),
            "Parent": (
                f"{project_url(ref.organization, team_project)}/_workitems/edit/{parent}"
                if parent and team_project
                else None
            ),
            "Note": _CUT if cut else None,
        },
        body="\n\n".join(parts),
        entries=entries,
    )
    return Document(text, title, parse_time(fields.get("System.ChangedDate")))


def _item(organization_id: str, project: Project, **values: Any) -> NormalizedExternalItem:
    access = item_access(project.access)
    is_public = access.mode is ItemAccessMode.public_in_source
    return NormalizedExternalItem(
        organization_id=UUID(organization_id),
        provider_key=PROVIDER,
        mime_type="text/plain",
        sync_version=1,
        visibility=(
            ExternalItemVisibility.org_wide if is_public else ExternalItemVisibility.restricted
        ),
        access=access,
        acl_hash=access.digest(),
        **values,
    )


def work_item(
    organization_id: str, project: Project, item: Mapping[str, Any], document: Document
) -> NormalizedExternalItem:
    fields = item["fields"]
    parent = number(fields.get("System.Parent"))
    return _item(
        organization_id,
        project,
        provider_item_id=work_item_id(project.ref, item["id"]),
        item_type=ExternalItemType.issue,
        title=document.title,
        source_url=f"{project.url}/_workitems/edit/{item['id']}",
        content_hash=hash_text(document.text),
        updated_at=document.updated_at,
        provider_parent_id=(
            work_item_id(project.ref, parent) if parent else f"project:{project.ref.key}"
        ),
        metadata={
            "kind": "work_item",
            "project": project.name,
            "number": item["id"],
            "work_item_type": str(fields.get("System.WorkItemType") or ""),
            "state": str(fields.get("System.State") or ""),
        },
    )


# -- pull requests -------------------------------------------------------------------------------


def pull_request_id(ref: ProjectRef, repository_id: str, item: int) -> str:
    return f"pull:{ref.key}:{repository_id}:{item}"


def pull_request_number(item: Mapping[str, Any]) -> int:
    found = number(item.get("pullRequestId"))
    if found is None:
        raise ConnectorContentError("Azure DevOps sent a pull request without a number")
    return found


def thread_entries(threads: Iterable[Mapping[str, Any]]) -> list[Entry]:
    """What people wrote; votes, pushes, and other system messages are left out."""
    found: list[tuple[datetime, int, int, Entry]] = []
    for thread in threads:
        comments = thread.get("comments")
        if thread.get("isDeleted") is True or not isinstance(comments, list):
            continue
        context = thread.get("threadContext")
        path = context.get("filePath") if isinstance(context, dict) else None
        for comment in comments:
            text = without_comments(str(comment.get("content") or ""))
            if comment.get("isDeleted") is True or comment.get("commentType") != "text" or not text:
                continue
            when = parse_time(comment.get("publishedDate"))
            entry = Entry(person(comment.get("author")), f"[{path}] {text}" if path else text, when)
            order = (number(thread.get("id")) or 0, number(comment.get("id")) or 0)
            found.append((when, *order, entry))
    return [row[3] for row in sorted(found, key=lambda row: row[:3])]


def pull_request_document(item: Mapping[str, Any], entries: Iterable[Entry]) -> Document:
    repository = item.get("repository")
    title = f"{str(item.get('title') or 'Untitled')[:1000]} (!{pull_request_number(item)})"
    created = parse_time(item.get("creationDate"))
    closed = item.get("closedDate")
    text = render_document(
        title,
        fields={
            "Type": "Pull request",
            "Repository": str((repository if isinstance(repository, dict) else {}).get("name")),
            "State": str(item.get("status") or "unknown"),
            "Author": person(item.get("createdBy")),
            "Created": created.strftime("%Y-%m-%d"),
        },
        body=without_comments(str(item.get("description") or "")),
        entries=entries,
    )
    return Document(text, title, parse_time(closed) if closed else created)


# -- files and wiki pages ------------------------------------------------------------------------


@dataclass(frozen=True)
class GitSource:
    """A repository (``repo``) or a wiki (``wiki``) and the part of it that is read."""

    kind: str
    id: str
    name: str
    repository_id: str
    branch: str | None
    root: str = "/"
    # Folders of a repository that a wiki shows already.
    skipped: tuple[str, ...] = ()

    @property
    def key(self) -> str:
        return f"{self.kind}:{self.id}"

    def scope(self) -> list[Any]:
        """Another value means that other files are read."""
        return [self.repository_id, self.branch, self.root, list(self.skipped)]


def file_item_id(ref: ProjectRef, source: GitSource, path: str) -> str:
    return f"{'page' if source.kind == 'wiki' else 'file'}:{ref.key}:{source.id}:{path}"


def is_below(path: str, folder: str) -> bool:
    return folder == "/" or path.startswith(f"{folder}/")


def page_path(path: str, root: str) -> str:
    """The wiki path of a file: a hyphen stands for a space, and %2D for a hyphen."""
    inner = path if root == "/" else path.removeprefix(root)
    return unquote(inner.removesuffix(".md").replace("-", " "))


def file_item(
    organization_id: str,
    project: Project,
    source: GitSource,
    path: str,
    blob: str,
    changed_at: str,
) -> NormalizedExternalItem:
    is_page = source.kind == "wiki"
    if is_page:
        shown = page_path(path, source.root)
        url = f"{project.url}/_wiki/wikis/{source.id}?pagePath={quote(shown, safe='')}"
    else:
        shown = path
        url = f"{project.url}/_git/{quote(source.name, safe='')}?path={quote(path, safe='')}"
    return _item(
        organization_id,
        project,
        provider_item_id=file_item_id(project.ref, source, path),
        item_type=ExternalItemType.wiki_page if is_page else ExternalItemType.cloud_file,
        title=f"{source.name}{shown}"[:1024],
        source_url=url,
        content_hash=hash_text(f"azure-devops-blob:{blob}"),
        updated_at=parse_time(changed_at),
        provider_parent_id=f"{source.key}:{path.rpartition('/')[0]}",
        metadata={
            "kind": "wiki_page" if is_page else "file",
            "project": project.name,
            "repository": source.name,
            "path": path,
        },
    )


def pull_request_item(
    organization_id: str,
    project: Project,
    repository: GitSource,
    item: Mapping[str, Any],
    document: Document,
) -> NormalizedExternalItem:
    item_number = pull_request_number(item)
    name = quote(repository.name, safe="")
    return _item(
        organization_id,
        project,
        provider_item_id=pull_request_id(project.ref, repository.id, item_number),
        item_type=ExternalItemType.issue,
        title=document.title,
        source_url=f"{project.url}/_git/{name}/pullrequest/{item_number}",
        content_hash=hash_text(document.text),
        updated_at=document.updated_at,
        provider_parent_id=f"{repository.key}:",
        metadata={
            "kind": "pull_request",
            "project": project.name,
            "repository": repository.name,
            "number": item_number,
            "state": str(item.get("status") or "unknown"),
        },
    )
