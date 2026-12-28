"""Pure functions: GitLab JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.providers.gitlab.access import confidential_access, item_access
from app.domains.connectors.providers.gitlab.project import Project
from app.domains.connectors.providers.gitlab.settings import FILES, ISSUES, MERGE_REQUESTS, WIKI
from app.domains.connectors.schemas.access import ItemAccess, ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "gitlab"
MAX_REFERENCES = 50
MAX_PATH_CHARS = 800
MAX_QUOTED_PATH = 1100  # the item's address must fit in 2048 characters
_PATH = r"[A-Za-z0-9_][A-Za-z0-9_.-]*(?:/[A-Za-z0-9_.-]+)+"
_REFERENCE = re.compile(
    rf"https://gitlab\.com/({_PATH})/-/(issues|work_items|merge_requests)/([0-9]{{1,9}})(?![0-9])"
    rf"|(?<![\w/.-])({_PATH})?([#!])([0-9]{{1,9}})(?!\w)"
)
_ISSUE_KEY = re.compile(r"(?<![\w-])(?!(?:UTF|SHA|ISO|RFC)-)[A-Z][A-Z0-9]{1,9}-[0-9]{1,7}(?![\w-])")
_BOT = re.compile(r"(?:project|group)_[0-9]+_bot(?:_\w+)?")


@dataclass(frozen=True)
class ThreadKind:
    """What differs between issues and merge requests."""

    kind: str
    name: str  # in item ids
    sign: str
    label: str
    listing: str  # in addresses, of the API and of the pages


ISSUE = ThreadKind(ISSUES, "issue", "#", "Issue", "issues")
MERGE_REQUEST = ThreadKind(MERGE_REQUESTS, "merge_request", "!", "Merge request", "merge_requests")


@dataclass(frozen=True)
class Document:
    text: str
    references: list[str]
    issue_keys: list[str]


def parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ConnectorContentError("GitLab sent an entry without a valid time") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def format_time(value: datetime) -> str:
    """Milliseconds, as GitLab shows them; the text sorts like the time."""
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03}Z"


def is_short_enough(path: str) -> bool:
    return len(path) <= MAX_PATH_CHARS and len(quote(path)) <= MAX_QUOTED_PATH


def thread_item_id(kind: ThreadKind, project_id: str, number: int) -> str:
    return f"{kind.name}:{project_id}{kind.sign}{number}"


def file_item_id(project_id: str, path: str) -> str:
    return f"file:{project_id}:{path}"


def wiki_item_id(project_id: str, slug: str) -> str:
    return f"wiki:{project_id}:{slug}"


def thread_number(thread: Mapping[str, Any]) -> int:
    number = thread.get("iid")
    if not isinstance(number, int):
        raise ConnectorContentError("GitLab sent an issue or merge request without a number")
    return number


def _username(author: Any) -> str:
    # GitLab gives the work of a deleted account to "ghost".
    return str((author if isinstance(author, dict) else {}).get("username") or "ghost")


def _visible(text: Any) -> str:
    """Text as readers see it: without HTML comments, which templates and attacks hide in."""
    parts: list[str] = []
    rest = str(text or "")
    while True:
        before, opening, hidden = rest.partition("<!--")
        parts.append(before)
        _, closing, rest = hidden.partition("-->")
        if not closing:  # no comment, or one without an end: keep its text
            return "".join([*parts, opening, hidden]).strip()


def _order(note: Mapping[str, Any]) -> tuple[datetime, int]:
    number = note.get("id")
    return parse_time(note.get("created_at")), number if isinstance(number, int) else 0


def comments_from_api(notes: Iterable[Mapping[str, Any]]) -> list[Entry]:
    """Comments that every reader of the issue or merge request can see, oldest first.

    Internal notes have fewer readers than their issue, so a note counts as internal unless
    GitLab says that it is not. ``confidential`` is the older name of the field. Notes written by
    GitLab itself and by access token bots are left out too.
    """
    entries = []
    for note in sorted(
        (
            note
            for note in notes
            if note.get("internal") is False
            and not note.get("confidential")
            and note.get("system") is False
        ),
        key=_order,
    ):
        text, author = _visible(note.get("body")), _username(note.get("author"))
        if not text or _BOT.fullmatch(author):
            continue
        position = note.get("position")
        if isinstance(position, dict):
            place = position.get("new_path") or position.get("old_path") or "file"
            text = f"[{place}] {text}"
        entries.append(Entry(author, text, parse_time(note.get("created_at"))))
    return entries


def find_references(text: str, project: Project, own_url: str) -> list[str]:
    """Addresses of the issues and merge requests named in ``text``, in reading order.

    One address form is used for links and for items, so the graph can match them.
    """
    links: dict[str, None] = {}
    for match in _REFERENCE.finditer(text):
        if match[1]:
            path, number = match[1], int(match[3])
            listing = "merge_requests" if match[2] == "merge_requests" else "issues"
        else:
            path, number = match[4] or project.path, int(match[6])
            listing = "issues" if match[5] == "#" else "merge_requests"
        url = f"https://gitlab.com/{path}/-/{listing}/{number}"
        if number and url.lower() != own_url.lower():
            links[url] = None
    return list(links)[:MAX_REFERENCES]


def _thread_url(kind: ThreadKind, project: Project, number: int) -> str:
    return f"{project.url}/-/{kind.listing}/{number}"


def _document(
    title: str,
    project: Project,
    fields: dict[str, str | None],
    body: str,
    entries: list[Entry],
    *,
    url: str,
    cut: bool = False,
) -> Document:
    spoken = "\n".join([title, body, *(entry.text for entry in entries)])
    references = find_references(spoken, project, url)
    text = render_document(
        title,
        fields={
            **fields,
            "References": " ".join(references),
            "Note": "Only the first comments are included." if cut else None,
        },
        body=body,
        entries=entries,
    )
    keys = list(dict.fromkeys(_ISSUE_KEY.findall(spoken)))[:MAX_REFERENCES]
    return Document(text, references, keys)


def _title(thread: Mapping[str, Any], kind: ThreadKind) -> str:
    title = str(thread.get("title") or "Untitled")[:1000]
    return f"{title} ({kind.sign}{thread_number(thread)})"


def thread_document(
    kind: ThreadKind,
    project: Project,
    thread: Mapping[str, Any],
    notes: Iterable[Mapping[str, Any]],
    *,
    cut: bool,
) -> Document:
    return _document(
        _title(thread, kind),
        project,
        {
            "Type": kind.label,
            "Project": project.path,
            "State": str(thread.get("state") or "unknown"),
            "Author": _username(thread.get("author")),
            "Created": parse_time(thread.get("created_at")).strftime("%Y-%m-%d"),
        },
        _visible(thread.get("description")),
        comments_from_api(notes),
        url=_thread_url(kind, project, thread_number(thread)),
        cut=cut,
    )


def wiki_slug(page: Mapping[str, Any]) -> str:
    slug = page.get("slug")
    if not isinstance(slug, str) or not slug:
        raise ConnectorContentError("GitLab sent a wiki page without its address")
    return slug


def _wiki_title(page: Mapping[str, Any]) -> str:
    return str(page.get("title") or wiki_slug(page))[:1000]


def _wiki_url(project: Project, slug: str) -> str:
    return f"{project.url}/-/wikis/{quote(slug)}"


def wiki_document(project: Project, page: Mapping[str, Any]) -> Document:
    return _document(
        _wiki_title(page),
        project,
        {"Type": "Wiki page", "Project": project.path},
        _visible(page.get("content")),
        [],
        url=_wiki_url(project, wiki_slug(page)),
    )


def _item(
    organization_id: str, project: Project, access: ItemAccess, **values: Any
) -> NormalizedExternalItem:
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


def thread_access(kind: ThreadKind, project: Project, thread: Mapping[str, Any]) -> ItemAccess:
    if kind is ISSUE and thread.get("confidential") is not False:
        return confidential_access(project.id, members_readable=project.members_readable)
    return item_access(project.modes.get(kind.kind), project.id, kind.kind)


def thread_item(
    organization_id: str,
    kind: ThreadKind,
    project: Project,
    thread: Mapping[str, Any],
    document: Document,
) -> NormalizedExternalItem:
    number = thread_number(thread)
    labels = thread.get("labels")
    return _item(
        organization_id,
        project,
        thread_access(kind, project, thread),
        provider_item_id=thread_item_id(kind, project.id, number),
        item_type=ExternalItemType.issue,
        title=_title(thread, kind),
        source_url=_thread_url(kind, project, number),
        content_hash=hash_text(document.text),
        updated_at=parse_time(thread.get("updated_at")),
        provider_parent_id=f"project:{project.id}",
        metadata={
            "kind": kind.name,
            "repository": project.path,
            "number": number,
            "state": str(thread.get("state") or "unknown"),
            "labels": [str(label) for label in labels] if isinstance(labels, list) else [],
            "references": document.references,
            "issue_keys": document.issue_keys,
        },
    )


def file_item(
    organization_id: str, project: Project, path: str, blob: str, changed_at: str
) -> NormalizedExternalItem:
    folder = path.rpartition("/")[0]
    return _item(
        organization_id,
        project,
        item_access(project.modes.get(FILES), project.id, FILES),
        provider_item_id=file_item_id(project.id, path),
        item_type=ExternalItemType.cloud_file,
        title=f"{project.name}/{path}",
        source_url=f"{project.url}/-/blob/{quote(project.branch or 'HEAD')}/{quote(path)}",
        content_hash=hash_text(f"gitlab-blob:{blob}"),
        updated_at=parse_time(changed_at),
        provider_parent_id=(f"folder:{project.id}:{folder}" if folder else f"project:{project.id}"),
        metadata={"kind": "file", "repository": project.path, "path": path},
    )


def wiki_item(
    organization_id: str, project: Project, page: Mapping[str, Any]
) -> NormalizedExternalItem:
    """GitLab does not say when a page changed; the project's own start is the only sure time."""
    slug, document = wiki_slug(page), wiki_document(project, page)
    return _item(
        organization_id,
        project,
        item_access(project.modes.get(WIKI), project.id, WIKI),
        provider_item_id=wiki_item_id(project.id, slug),
        item_type=ExternalItemType.wiki_page,
        title=_wiki_title(page),
        source_url=_wiki_url(project, slug),
        content_hash=hash_text(document.text),
        updated_at=parse_time(project.created_at),
        provider_parent_id=f"project:{project.id}",
        metadata={
            "kind": "wiki_page",
            "repository": project.path,
            "slug": slug,
            "updated_at_known": False,
            "references": document.references,
            "issue_keys": document.issue_keys,
        },
    )
