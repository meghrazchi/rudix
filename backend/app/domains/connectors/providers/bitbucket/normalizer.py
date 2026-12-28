"""Pure functions: Bitbucket JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.providers.bitbucket.access import item_access
from app.domains.connectors.providers.bitbucket.repository import Repository
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "bitbucket"
SITE = "https://bitbucket.org"
MAX_REFERENCES = 50
MAX_PATH_CHARS = 800
MAX_QUOTED_PATH = 1100  # the item's address must fit in 2048 characters
_REFERENCE = re.compile(
    r"https://bitbucket\.org/([A-Za-z0-9_.{}-]+/[A-Za-z0-9_.-]+)/pull-requests/([0-9]{1,9})(?![0-9])"
    r"|(?<!\w)pull request #([0-9]{1,9})(?!\w)",
    re.IGNORECASE,
)
_ISSUE_KEY = re.compile(r"(?<![\w-])(?!(?:UTF|SHA|ISO|RFC)-)[A-Z][A-Z0-9]{1,9}-[0-9]{1,7}(?![\w-])")


@dataclass(frozen=True)
class Document:
    text: str
    references: list[str]
    issue_keys: list[str]


def parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ConnectorContentError("Bitbucket sent an entry without a valid time") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def format_time(value: datetime) -> str:
    """Microseconds, as Bitbucket keeps them; the text sorts like the time."""
    return value.astimezone(UTC).isoformat(timespec="microseconds")


def is_short_enough(path: str) -> bool:
    return len(path) <= MAX_PATH_CHARS and len(quote(path)) <= MAX_QUOTED_PATH


def pull_request_item_id(key: str, number: int) -> str:
    return f"pull_request:{key}#{number}"


def file_item_id(key: str, path: str) -> str:
    return f"file:{key}:{path}"


def pull_request_number(pull_request: Mapping[str, Any]) -> int:
    number = pull_request.get("id")
    if not isinstance(number, int):
        raise ConnectorContentError("Bitbucket sent a pull request without a number")
    return number


def _name(account: Any) -> str:
    """The name people see; Bitbucket leaves out closed accounts."""
    return str((account if isinstance(account, dict) else {}).get("display_name") or "Former user")


def _raw(value: Any) -> str:
    return str((value if isinstance(value, dict) else {}).get("raw") or "").strip()


def comments_from_api(comments: Iterable[Mapping[str, Any]]) -> list[Entry]:
    """Published comments of people. ``pending`` ones are drafts only their author can see."""
    entries = []
    for comment in comments:
        user, text = comment.get("user"), _raw(comment.get("content"))
        if (
            not text
            or comment.get("deleted")
            or comment.get("pending")
            or (isinstance(user, dict) and user.get("type") == "app_user")
        ):
            continue
        place = comment.get("inline")
        if isinstance(place, dict):
            text = f"[{place.get('path') or 'file'}] {text}"
        entries.append(Entry(_name(user), text, parse_time(comment.get("created_on"))))
    return entries


def _pull_request_url(full_name: str, number: int) -> str:
    return f"{SITE}/{quote(full_name)}/pull-requests/{number}"


def find_references(text: str, repository: Repository, own_number: int) -> list[str]:
    """Addresses of the pull requests named in ``text``, in reading order."""
    own_url = _pull_request_url(repository.full_name, own_number).lower()
    links: dict[str, None] = {}
    for match in _REFERENCE.finditer(text):
        number = int(match[2] or match[3])
        url = _pull_request_url(match[1] or repository.full_name, number)
        if number and url.lower() != own_url:
            links[url] = None
    return list(links)[:MAX_REFERENCES]


def _title(pull_request: Mapping[str, Any]) -> str:
    title = str(pull_request.get("title") or "Untitled")[:1000]
    return f"{title} (#{pull_request_number(pull_request)})"


def _state(pull_request: Mapping[str, Any]) -> str:
    return str(pull_request.get("state") or "unknown").lower()


def pull_request_document(
    repository: Repository,
    pull_request: Mapping[str, Any],
    comments: Iterable[Mapping[str, Any]],
    *,
    cut: bool,
) -> Document:
    title, body = _title(pull_request), _raw(pull_request.get("summary"))
    entries = comments_from_api(comments)
    spoken = "\n".join([title, body, *(entry.text for entry in entries)])
    references = find_references(spoken, repository, pull_request_number(pull_request))
    text = render_document(
        title,
        fields={
            "Type": "Pull request",
            "Repository": repository.full_name,
            "State": _state(pull_request),
            "Author": _name(pull_request.get("author")),
            "Created": parse_time(pull_request.get("created_on")).strftime("%Y-%m-%d"),
            "References": " ".join(references),
            "Note": "Only the first comments are included." if cut else None,
        },
        body=body,
        entries=entries,
    )
    return Document(
        text, references, list(dict.fromkeys(_ISSUE_KEY.findall(spoken)))[:MAX_REFERENCES]
    )


def _item(organization_id: str, repository: Repository, **values: Any) -> NormalizedExternalItem:
    access = item_access(repository.mode, repository.key)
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


def pull_request_item(
    organization_id: str,
    repository: Repository,
    pull_request: Mapping[str, Any],
    document: Document,
) -> NormalizedExternalItem:
    number = pull_request_number(pull_request)
    return _item(
        organization_id,
        repository,
        provider_item_id=pull_request_item_id(repository.key, number),
        item_type=ExternalItemType.issue,
        title=_title(pull_request),
        source_url=_pull_request_url(repository.full_name, number),
        content_hash=hash_text(document.text),
        updated_at=parse_time(pull_request.get("updated_on")),
        provider_parent_id=f"repo:{repository.key}",
        metadata={
            "kind": "pull_request",
            "repository": repository.full_name,
            "number": number,
            "state": _state(pull_request),
            "references": document.references,
            "issue_keys": document.issue_keys,
        },
    )


# In place of a text; no text of a file holds a zero byte.
_UNREADABLE = b"\x00unreadable"


def file_item(
    organization_id: str, repository: Repository, path: str, text: bytes | None, changed_at: str
) -> NormalizedExternalItem:
    """``text`` is None for a file that is there and cannot be read now."""
    folder = path.rpartition("/")[0]
    place = f"{quote(repository.full_name)}/src/{quote(repository.branch or 'HEAD', safe='')}"
    return _item(
        organization_id,
        repository,
        provider_item_id=file_item_id(repository.key, path),
        item_type=ExternalItemType.cloud_file,
        title=f"{repository.name}/{path}",
        source_url=f"{SITE}/{place}/{quote(path)}",
        content_hash=hashlib.sha256(_UNREADABLE if text is None else text).hexdigest(),
        updated_at=parse_time(changed_at),
        provider_parent_id=(
            f"folder:{repository.key}:{folder}" if folder else f"repo:{repository.key}"
        ),
        metadata={"kind": "file", "repository": repository.full_name, "path": path},
    )
