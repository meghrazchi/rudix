"""Pure functions: GitHub JSON to text and ``NormalizedExternalItem``."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote
from uuid import UUID

from app.domains.connectors.providers.github.access import item_access
from app.domains.connectors.schemas.access import ItemAccessMode
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.domains.connectors.services.provider_adapter import ConnectorContentError
from app.models.enums import ExternalItemType, ExternalItemVisibility

PROVIDER = "github"
MAX_REFERENCES = 50
_TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_REPO = r"[A-Za-z0-9][A-Za-z0-9_-]*/[A-Za-z0-9._-]+"
_REFERENCE = re.compile(
    rf"https://github\.com/({_REPO})/(?:issues|pull)/([0-9]{{1,9}})(?![0-9])"
    rf"|(?<![\w/.-])({_REPO})?#([0-9]{{1,9}})(?!\w)"
)
_ISSUE_KEY = re.compile(r"(?<![\w-])(?!(?:UTF|SHA|ISO|RFC)-)[A-Z][A-Z0-9]{1,9}-[0-9]{1,7}(?![\w-])")


@dataclass(frozen=True)
class Repository:
    """What a run keeps about a repository; ``key`` is the configured name in lower case."""

    key: str
    id: int
    full_name: str
    branch: str
    access: str

    @classmethod
    def from_api(cls, key: str, data: Mapping[str, Any], access: ItemAccessMode) -> Repository:
        values = (data.get("id"), data.get("full_name"), data.get("default_branch"))
        if not isinstance(values[0], int) or not all(values):
            raise ConnectorContentError("GitHub sent a repository without its fields")
        return cls(key, values[0], str(values[1]), str(values[2]), access.value)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def url(self) -> str:
        return f"https://github.com/{self.full_name}"


@dataclass(frozen=True)
class Comment:
    """A comment or review with what decides its place in the document."""

    entry: Entry
    order: tuple[datetime, str, int]


def parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ConnectorContentError("GitHub sent an entry without a valid time") from None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def format_time(value: datetime) -> str:
    return value.astimezone(UTC).strftime(_TIME_FORMAT)


def issue_item_id(key: str, number: int) -> str:
    return f"issue:{key}#{number}"


def file_item_id(key: str, path: str) -> str:
    return f"file:{key}:{path}"


def is_pull_request(issue: Mapping[str, Any]) -> bool:
    return isinstance(issue.get("pull_request"), dict)


def issue_number(issue: Mapping[str, Any]) -> int:
    number = issue.get("number")
    if not isinstance(number, int):
        raise ConnectorContentError("GitHub sent an issue without a number")
    return number


def _login(user: Any) -> str:
    # GitHub shows a deleted account as "ghost".
    return str((user if isinstance(user, dict) else {}).get("login") or "ghost")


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


def comments_from_api(kind: str, entries: Iterable[Mapping[str, Any]]) -> list[Comment]:
    """Comments (``comment``), review summaries (``review``), and code remarks (``remark``).

    Left out: bots, empty reviews, and the signed-in person's own unsent review drafts.
    """
    found: list[Comment] = []
    for entry in entries:
        text = _visible(entry.get("body"))
        user = entry.get("user")
        is_bot = isinstance(user, dict) and user.get("type") == "Bot"
        if not text or is_bot or entry.get("state") == "PENDING":
            continue
        when = parse_time(entry.get("submitted_at" if kind == "review" else "created_at"))
        if kind == "remark":
            text = f"[{entry.get('path') or 'file'}] {text}"
        number = entry.get("id")
        order = (when, kind, number if isinstance(number, int) else 0)
        found.append(Comment(Entry(_login(user), text, when), order))
    return found


def find_references(text: str, repository: Repository, own_number: int) -> list[str]:
    """Links to the GitHub issues and pull requests named in ``text``, in reading order.

    One address form (``/issues/N``, which GitHub also opens for pull requests) is used for
    links and for items, so the graph can match them.
    """
    links: dict[str, None] = {}
    for match in _REFERENCE.finditer(text):
        name = match[1] or match[3] or repository.full_name
        if name.lower() in {repository.full_name.lower(), repository.key}:
            name = repository.full_name
        number = int(match[2] or match[4])
        if number and (name, number) != (repository.full_name, own_number):
            links[f"https://github.com/{name}/issues/{number}"] = None
    return list(links)[:MAX_REFERENCES]


@dataclass(frozen=True)
class IssueDocument:
    text: str
    references: list[str]
    issue_keys: list[str]


def _state(issue: Mapping[str, Any]) -> str:
    pull_request = issue.get("pull_request")
    if isinstance(pull_request, dict) and pull_request.get("merged_at"):
        return "merged"
    return str(issue.get("state") or "unknown")


def issue_document(
    repository: Repository, issue: Mapping[str, Any], comments: Iterable[Comment], *, cut: bool
) -> IssueDocument:
    number = issue_number(issue)
    title = str(issue.get("title") or "Untitled")
    body = _visible(issue.get("body"))
    ordered = sorted(comments, key=lambda comment: comment.order)
    spoken = "\n".join([title, body, *(comment.entry.text for comment in ordered)])
    references = find_references(spoken, repository, number)
    kind = "Pull request" if is_pull_request(issue) else "Issue"
    text = render_document(
        f"{title} (#{number})",
        fields={
            "Type": kind,
            "Repository": repository.full_name,
            "State": _state(issue),
            "Author": _login(issue.get("user")),
            "Created": parse_time(issue.get("created_at")).strftime("%Y-%m-%d"),
            "References": " ".join(references),
            "Note": "Only the first comments are included." if cut else None,
        },
        body=body,
        entries=[comment.entry for comment in ordered],
    )
    keys = list(dict.fromkeys(_ISSUE_KEY.findall(spoken)))[:MAX_REFERENCES]
    return IssueDocument(text, references, keys)


def _item(organization_id: str, repository: Repository, **values: Any) -> NormalizedExternalItem:
    access = item_access(repository.access, repository.id, repository.key)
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


def issue_item(
    organization_id: str,
    repository: Repository,
    issue: Mapping[str, Any],
    document: IssueDocument,
) -> NormalizedExternalItem:
    number = issue_number(issue)
    labels = [
        str(label["name"])
        for label in issue.get("labels") or []
        if isinstance(label, dict) and label.get("name")
    ]
    return _item(
        organization_id,
        repository,
        provider_item_id=issue_item_id(repository.key, number),
        item_type=ExternalItemType.issue,
        title=f"{str(issue.get('title') or 'Untitled')[:1000]} (#{number})",
        source_url=f"{repository.url}/issues/{number}",
        content_hash=hash_text(document.text),
        updated_at=parse_time(issue.get("updated_at")),
        provider_parent_id=f"repo:{repository.key}",
        metadata={
            "kind": "pull_request" if is_pull_request(issue) else "issue",
            "repository": repository.full_name,
            "number": number,
            "state": _state(issue),
            "labels": labels,
            "references": document.references,
            "issue_keys": document.issue_keys,
        },
    )


def file_item(
    organization_id: str, repository: Repository, path: str, blob_sha: str, changed_at: str
) -> NormalizedExternalItem:
    name = repository.full_name.split("/")[1]
    folder = path.rpartition("/")[0]
    return _item(
        organization_id,
        repository,
        provider_item_id=file_item_id(repository.key, path),
        item_type=ExternalItemType.cloud_file,
        title=f"{name}/{path}",
        source_url=f"{repository.url}/blob/{quote(repository.branch)}/{quote(path)}",
        content_hash=hash_text(f"github-blob:{blob_sha}"),
        updated_at=parse_time(changed_at),
        provider_parent_id=(
            f"folder:{repository.key}:{folder}" if folder else f"repo:{repository.key}"
        ),
        metadata={"kind": "file", "repository": repository.full_name, "path": path},
    )
