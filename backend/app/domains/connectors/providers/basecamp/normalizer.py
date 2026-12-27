"""Basecamp JSON to items and text. Pure functions."""

from __future__ import annotations

import html
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.basecamp.config import Settings
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_dict, hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType

MAX_TITLE = 1024
MAX_HTML = 2_000_000
_WEB_HOSTS = ("https://3.basecamp.com/", "https://app.basecamp.com/")
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
# Tags after which a new line begins.
_BREAKS = frozenset(
    "br div p li ul ol tr table blockquote pre h1 h2 h3 h4 h5 h6 h7 h8 figure hr".split()
)


@dataclass(frozen=True)
class Kind:
    """One sort of content: its name at Basecamp and what holds it."""

    type: str
    prefix: str
    path: str
    parents: tuple[str, ...]
    tool: str
    item_type: ExternalItemType


MESSAGE = Kind(
    "Message", "message", "messages", ("Message::Board",), "message_board", ExternalItemType.thread
)
DOCUMENT = Kind(
    "Document", "document", "documents", ("Vault",), "vault", ExternalItemType.wiki_page
)
TODO = Kind("Todo", "todo", "todos", ("Todolist", "Todoset"), "todoset", ExternalItemType.issue)
UPLOAD = Kind("Upload", "upload", "uploads", ("Vault",), "vault", ExternalItemType.cloud_file)
KINDS: Mapping[str, Kind] = {kind.type: kind for kind in (MESSAGE, DOCUMENT, TODO, UPLOAD)}
BY_PREFIX: Mapping[str, Kind] = {kind.prefix: kind for kind in KINDS.values()}


def wanted_kinds(settings: Settings) -> list[Kind]:
    flags = (
        (MESSAGE, settings.include_messages),
        (DOCUMENT, settings.include_documents),
        (TODO, settings.include_todos),
        (UPLOAD, settings.include_files),
    )
    return [kind for kind, wanted in flags if wanted]


@dataclass(frozen=True)
class Scope:
    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None


@dataclass(frozen=True)
class Project:
    id: str
    name: str
    # Names of the tools that are switched on; None when Basecamp did not say.
    tools: frozenset[str] | None


def project_of(row: Mapping[str, Any]) -> Project | None:
    """A project of the list of active projects, or None."""
    if type(row.get("id")) is not int or row.get("status") not in (None, "active"):
        return None
    dock = row.get("dock")
    tools = None
    if isinstance(dock, list):
        tools = frozenset(
            str(tool.get("name"))
            for tool in dock
            if isinstance(tool, dict) and tool.get("enabled") is True
        )
    return Project(str(row["id"]), text_of(row.get("name")).strip() or "Project", tools)


def text_of(value: object) -> str:
    """JSON allows halves of a character, which cannot be stored or hashed."""
    return value.encode("utf-8", "replace").decode("utf-8") if isinstance(value, str) else ""


def _unescape(text: str) -> str:
    """Characters written as ``&...;``. Python refuses a number of thousands of digits."""
    try:
        return html.unescape(text)
    except ValueError:
        return text


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def html_text(value: object) -> str:
    """The words of rich text. One pass over the pieces, however the tags are nested."""
    pieces = text_of(value)[:MAX_HTML].split("<")
    out = [pieces[0]]
    for piece in pieces[1:]:
        tag, closed, rest = piece.partition(">")
        if not closed:
            out.append(f"<{piece}")
            continue
        words = tag.strip("/ \n").split(maxsplit=1)
        if words and words[0].lower() in _BREAKS:
            out.append("\n")
        out.append(rest)
    lines = (line.strip() for line in _unescape("".join(out)).split("\n"))
    return "\n".join(line for line in lines if line)


def moment(value: object) -> datetime:
    try:
        found = datetime.fromisoformat(text_of(value).replace("Z", "+00:00"))
        found = found if found.tzinfo else found.replace(tzinfo=UTC)
        return found.astimezone(UTC)
    except (ValueError, OverflowError):
        return _EPOCH


def title_of(row: Mapping[str, Any]) -> str:
    for name in ("title", "subject", "content", "filename"):
        # Titles are plain text, unlike the rich text bodies.
        value = " ".join(text_of(row.get(name))[: MAX_TITLE * 2].split())
        if value:
            return value[:MAX_TITLE]
    return "Untitled"


def is_live(row: Mapping[str, Any], kind: Kind, project: str) -> bool:
    """Published, not archived or trashed, in this project, and held by the expected tool."""
    return (
        type(row.get("id")) is int
        and row.get("status") == "active"
        and row.get("type") == kind.type
        and _mapping(row.get("bucket")).get("id") == int(project)
        and _mapping(row.get("parent")).get("type") in kind.parents
    )


def document_text(
    row: Mapping[str, Any],
    kind: Kind,
    project_name: str,
    comments: Sequence[Mapping[str, Any]],
) -> str:
    fields: dict[str, str] = {"Project": project_name, "Type": kind.prefix.title()}
    body = html_text(row.get("content"))
    if kind is TODO:
        people = row.get("assignees")
        names = sorted(
            text_of(person.get("name"))
            for person in (people if isinstance(people, list) else [])
            if isinstance(person, Mapping)
        )
        if _mapping(row.get("parent")).get("type") == "Todolist":
            fields["List"] = text_of(_mapping(row.get("parent")).get("title"))
        fields["State"] = "completed" if row.get("completed") is True else "open"
        fields["Due"] = text_of(row.get("due_on"))
        fields["Assigned to"] = ", ".join(name for name in names if name)
        body = html_text(row.get("description"))
    entries = [
        Entry(
            author=text_of(_mapping(comment.get("creator")).get("name")) or "Somebody",
            text=html_text(comment.get("content")),
            created_at=moment(comment.get("created_at")),
        )
        for comment in comments
        if comment.get("status") == "active"
    ]
    return render_document(title_of(row), fields=fields, body=body, entries=entries)


def web_address(row: Mapping[str, Any], account: str, project: str, kind: Kind) -> str:
    url = text_of(row.get("app_url"))
    if url.startswith(_WEB_HOSTS) and len(url) <= 2048:
        return url
    return f"https://3.basecamp.com/{account}/buckets/{project}/{kind.path}/{row['id']}"


def item_id(kind: Kind, account: str, project: str, recording: object) -> str:
    return f"{kind.prefix}:{account}:{project}:{recording}"


def wanted_file(settings: Settings, row: Mapping[str, Any]) -> tuple[str, str] | None:
    """(file name, MIME type) of an upload that is synced."""
    name = text_of(row.get("filename"))[:255]
    mime, size = settings.mime_for(name), row.get("byte_size")
    if mime is None or type(size) is not int or not 0 < size <= settings.max_bytes:
        return None
    return name, mime


def record(
    scope: Scope,
    row: Mapping[str, Any],
    kind: Kind,
    account: str,
    project: str,
    access: ItemAccess,
    *,
    text: str | None = None,
    mime_type: str = "text/plain",
) -> NormalizedExternalItem:
    """An item with its text, or an uploaded file when there is none."""
    if text is None:
        digest = hash_dict([row.get("filename"), row.get("byte_size"), row.get("updated_at")])
    else:
        digest = hash_text(text)
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key="basecamp",
        provider_item_id=item_id(kind, account, project, row["id"]),
        item_type=kind.item_type,
        title=title_of(row),
        source_url=web_address(row, account, project, kind),
        content_hash=digest,
        updated_at=moment(row.get("updated_at")),
        sync_version=1,
        mime_type=mime_type,
        metadata={"project_id": project, "hash": digest},
        access=access,
    )
