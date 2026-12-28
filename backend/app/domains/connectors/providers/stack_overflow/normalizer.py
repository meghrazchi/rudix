"""Stack Overflow JSON to text and ``NormalizedExternalItem``. Pure functions.

The same question renders to the same bytes, whether it came from a list or was read by id.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.stack_overflow.config import Account
from app.domains.connectors.providers.stack_overflow.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.content_hash import hash_text
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_BLOCKS = frozenset(
    "address article blockquote br div dl dt dd figure h1 h2 h3 h4 h5 h6 hr li ol p pre "
    "section table tr ul".split()
)
_ARTICLE_TYPES = {
    "knowledgeArticle": "Knowledge article",
    "announcement": "Announcement",
    "policy": "Policy",
    "howToGuide": "How-to guide",
}
# The plural path of the website per kind of item.
_WEB_PATHS = {"question": "questions", "article": "articles", "collection": "collections"}

Row = Mapping[str, Any]


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


@dataclass(frozen=True)
class Answer:
    row: Row
    comments: Sequence[Row]


class _Text(SafeHTMLParser):
    """Keeps the line breaks and spaces of code blocks, collapses the rest."""

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[tuple[bool, str]] = []
        self._hidden = 0
        self._code = 0

    def _add(self, text: str) -> None:
        self.parts.append((self._code > 0, text))

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._hidden += 1
        elif tag in _BLOCKS:
            self._add("\n")
        elif tag in ("td", "th"):
            self._add(" ")
        if tag == "pre":
            self._code += 1

    def handle_endtag(self, tag: str) -> None:
        if tag == "pre":
            self._code = max(0, self._code - 1)
        if tag in ("script", "style"):
            self._hidden = max(0, self._hidden - 1)
        elif tag in _BLOCKS:
            self._add("\n")

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self._add(data)


def html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(html)
    parser.close()
    runs: list[tuple[bool, str]] = []
    for code, text in parser.parts:
        if runs and runs[-1][0] == code:
            runs[-1] = (code, runs[-1][1] + text)
        else:
            runs.append((code, text))
    shown = [
        text if code else re.sub(r" ?\n[ \n]*\n ?", "\n\n", re.sub(r"[ \t\xa0]+", " ", text))
        for code, text in runs
    ]
    return "".join(shown).strip()


def timestamp(value: object) -> datetime:
    """An ISO time; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def _day(value: object) -> str | None:
    moment = timestamp(value)
    return None if moment == _EPOCH else moment.strftime("%Y-%m-%d")


def _name(row: Row) -> str:
    owner = row.get("owner")
    name = owner.get("name") if isinstance(owner, Mapping) else None
    return str(name or "").strip() or "Unknown user"


def _score(row: Row) -> str:
    value = row.get("score")
    return str(value) if type(value) is int else "0"


def _tags(row: Row) -> str | None:
    names = [
        str(tag.get("name") or "")
        for tag in row.get("tags") or []
        if isinstance(tag, Mapping) and tag.get("name")
    ]
    return ", ".join(sorted(names)) or None


def _status(row: Row) -> str | None:
    marks = [
        word
        for key, word in (("isClosed", "Closed"), ("isObsolete", "Obsolete"))
        if row.get(key) is True
    ]
    return ", ".join(marks) or None


def title_of(kind: str, row: Row) -> str:
    return str(row.get("title") or "").strip()[:1024] or f"{kind.capitalize()} {row['id']}"


def _comments(rows: Sequence[Row], heading: str) -> str:
    lines = []
    for row in sorted(rows, key=lambda item: (timestamp(item.get("creationDate")), item["id"])):
        text = str(row.get("body") or "").strip()
        if text:
            author = str(row.get("ownerDisplayName") or "").strip() or "Unknown user"
            day = _day(row.get("creationDate"))
            lines.append(f"- {author}{f' ({day})' if day else ''}: {text}")
    return "\n".join([heading, *lines]) if lines else ""


def _clip(text: str) -> str:
    return text if len(text) <= MAX_TEXT_CHARS else text[:MAX_TEXT_CHARS] + "\n[truncated]\n"


def question_text(row: Row, comments: Sequence[Row], answers: Sequence[Answer]) -> str:
    ordered = sorted(
        answers,
        key=lambda a: (
            a.row.get("isAccepted") is not True,
            timestamp(a.row.get("creationDate")),
            a.row["id"],
        ),
    )
    parts = [html_to_text(str(row.get("body") or ""))]
    parts.append(_comments(comments, "Comments on the question:"))
    for answer in ordered:
        accepted = "Accepted answer" if answer.row.get("isAccepted") is True else "Answer"
        day = _day(answer.row.get("creationDate"))
        head = f"{accepted} by {_name(answer.row)}{f' ({day})' if day else ''}, "
        said = html_to_text(str(answer.row.get("body") or ""))
        parts.append(f"{head}score {_score(answer.row)}:\n{said}")
        parts.append(_comments(answer.comments, "Comments on this answer:"))
    fields = {
        "Type": "Question",
        "Tags": _tags(row),
        "Score": _score(row),
        "Asked by": _name(row),
        "Asked on": _day(row.get("creationDate")),
        "Status": _status(row),
        "Accepted answer": "Yes" if any(a.row.get("isAccepted") is True for a in answers) else "No",
    }
    body = "\n\n".join(part for part in parts if part)
    return _clip(render_document(title_of("question", row), fields=fields, body=body))


def article_text(row: Row, comments: Sequence[Row]) -> str:
    fields = {
        "Type": _ARTICLE_TYPES.get(str(row.get("type")), "Article"),
        "Tags": _tags(row),
        "Score": _score(row),
        "Written by": _name(row),
        "Written on": _day(row.get("creationDate")),
        "Status": _status(row),
    }
    parts = [html_to_text(str(row.get("body") or "")), _comments(comments, "Comments:")]
    body = "\n\n".join(part for part in parts if part)
    return _clip(render_document(title_of("article", row), fields=fields, body=body))


def collection_text(row: Row) -> str:
    listed = [
        f"- {'Article' if entry.get('type') == 'article' else 'Question'}: {entry.get('title')}"
        for entry in row.get("content") or []
        if isinstance(entry, Mapping) and entry.get("title")
    ]
    parts = [str(row.get("description") or "").strip()]
    if listed:
        parts.append("\n".join(["Contents:", *listed]))
    fields = {"Type": "Collection", "Curated by": _name(row)}
    body = "\n\n".join(part for part in parts if part)
    return _clip(render_document(title_of("collection", row), fields=fields, body=body))


def _link(account: Account, kind: str, row: Row) -> str:
    """The page of the item: the address of the answer only when it is on the team's site."""
    given = str(row.get("webUrl") or "")
    root = account.web_root
    host = root.split("/")[2]
    if given.startswith(f"https://{host}/") and len(given) <= 2048:
        return given
    return f"{root}/{_WEB_PATHS[kind]}/{row['id']}"


def build_item(
    scope: Scope,
    account: Account,
    access: ItemAccess,
    kind: str,
    row: Row,
    *,
    text_hash: str,
) -> NormalizedExternalItem:
    item_type = ExternalItemType.thread if kind == "question" else ExternalItemType.wiki_page
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=f"{kind}:{row['id']}",
        item_type=item_type,
        title=title_of(kind, row),
        source_url=_link(account, kind, row),
        content_hash=text_hash if len(text_hash) == 64 else hash_text(text_hash),
        updated_at=max(
            timestamp(row.get("lastActivityDate")),
            timestamp(row.get("lastEditDate")),
            timestamp(row.get("creationDate")),
        ),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata={"text_hash": text_hash},
        access=access,
    )
