"""Discourse JSON to text and ``NormalizedExternalItem``. Pure functions.

Only what every reader of a topic sees becomes text: regular and moderator posts that are not
hidden, deleted or withdrawn. Whispers and small notes are left out.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from app.domains.connectors.providers.discourse.config import Account
from app.domains.connectors.providers.discourse.registration import PROVIDER_KEY
from app.domains.connectors.schemas.access import ItemAccess
from app.domains.connectors.schemas.connectors import NormalizedExternalItem
from app.domains.connectors.sdk.html_text import SafeHTMLParser
from app.domains.connectors.sdk.transcript import Entry, render_document
from app.models.enums import ExternalItemType, ExternalItemVisibility

MAX_TEXT_CHARS = 1_000_000
MAX_POST_CHARS = 200_000
# Regular post and moderator post. 3 is a small note, 4 a whisper.
_SHOWN_TYPES = (1, 2)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_BLOCKS = frozenset(
    "aside article blockquote br details div dl dt dd figure h1 h2 h3 h4 h5 h6 hr li ol p pre "
    "section summary table tr ul".split()
)

Row = Mapping[str, Any]


@dataclass(frozen=True)
class Scope:
    """Whose item this is."""

    organization_id: UUID
    connection_id: UUID
    external_source_id: UUID | None = None


class _Text(SafeHTMLParser):
    """Keeps the lines of code blocks, collapses the spaces of everything else."""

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
        elif tag == "img":
            self._add(str(dict(attrs).get("alt") or ""))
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


def _tidy(text: str) -> str:
    """One space between words and at most one empty line, in linear time."""
    lines: list[str] = []
    for line in text.split("\n"):
        line = " ".join(line.split())
        if line or (lines and lines[-1]):
            lines.append(line)
    return "\n".join(lines)


def html_to_text(html: str) -> str:
    parser = _Text()
    parser.feed(html[:MAX_POST_CHARS])
    parser.close()
    runs: list[tuple[bool, list[str]]] = []
    for code, text in parser.parts:
        if not runs or runs[-1][0] != code:
            runs.append((code, []))
        runs[-1][1].append(text)
    shown = ["".join(texts) if code else _tidy("".join(texts)) for code, texts in runs]
    return "\n".join(part.strip("\n") for part in shown if part.strip()).strip()


def timestamp(value: object) -> datetime:
    """An ISO time; the epoch when it is absent, so hashes stay stable."""
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return _EPOCH
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def is_shown(post: object) -> bool:
    """A missing field is not taken for "no restriction"."""
    return (
        isinstance(post, Mapping)
        and type(post.get("id")) is int
        and post.get("post_type") in _SHOWN_TYPES
        and post.get("hidden") is False
        and post.get("deleted_at") is None
        and post.get("user_deleted") is not True
    )


def _sound(text: str) -> str:
    """Without halves of a character, which cannot be stored or hashed."""
    return text.encode("utf-8", "replace").decode("utf-8")


def title_of(row: Row, number: int) -> str:
    return _sound(str(row.get("title") or "").strip()[:1024]) or f"Topic {number}"


def tag_names(row: Row) -> str:
    tags = row.get("tags")
    names = [
        str(tag.get("name") or "") if isinstance(tag, Mapping) else str(tag)
        for tag in (tags if isinstance(tags, list) else [])
    ]
    return ", ".join(sorted(name for name in names if name))


def _order(post: Row) -> tuple[int, int]:
    number = post.get("post_number")
    return (number if type(number) is int else 0, post["id"])


def topic_text(
    topic: Row, number: int, category: str, posts: Sequence[Row], *, truncated: bool
) -> str:
    entries = []
    for post in sorted(posts, key=_order):
        author = str(post.get("name") or post.get("username") or "").strip() or "Unknown user"
        said = html_to_text(str(post.get("cooked") or ""))
        entries.append(Entry(author, said, timestamp(post.get("created_at"))))
    text = render_document(
        title_of(topic, number),
        fields={"Type": "Topic", "Category": category, "Tags": tag_names(topic) or None},
        entries=entries,
    )
    text = _sound(text)
    if len(text) > MAX_TEXT_CHARS:
        return text[:MAX_TEXT_CHARS] + "\n[truncated]\n"
    return text + "\n[truncated]\n" if truncated else text


def item_id(account: Account, number: int) -> str:
    return f"{account.site}:{number}"


def _link(account: Account, number: int, row: Row) -> str:
    slug = str(row.get("slug") or "")
    named = f"{slug}/" if re.fullmatch(r"[A-Za-z0-9_%-]{1,300}", slug) else ""
    return f"{account.web_root}/t/{named}{number}"


def build_item(
    scope: Scope, account: Account, access: ItemAccess, row: Row, *, text_hash: str
) -> NormalizedExternalItem:
    number: int = row["id"]
    return NormalizedExternalItem(
        organization_id=scope.organization_id,
        connection_id=scope.connection_id,
        external_source_id=scope.external_source_id,
        provider_key=PROVIDER_KEY,
        provider_item_id=item_id(account, number),
        item_type=ExternalItemType.thread,
        title=title_of(row, number),
        source_url=_link(account, number, row),
        content_hash=text_hash,
        updated_at=max(
            timestamp(row.get("last_posted_at")),
            timestamp(row.get("bumped_at")),
            timestamp(row.get("created_at")),
        ),
        sync_version=1,
        mime_type="text/plain",
        visibility=ExternalItemVisibility.restricted,
        acl_hash=access.digest(),
        metadata={"text_hash": text_hash},
        access=access,
    )
