"""References to other documents found in a document (1.4.0, R14-05).

Pure functions, no database and no model call:

- ``extract_document_links`` reads the hyperlinks of a PDF (link annotations) or a DOCX
  file (external hyperlink relationships), normalized and capped;
- ``find_mentions`` finds, in one piece of text, links, file names, titles named after a
  cue such as "see" or "refer to" (quoted or capitalized), and identifiers matching the
  configured patterns ("POL-1234");
- ``normalize_*`` and ``mention_hash`` give the keys the resolver matches on.

The text is untrusted: a mention is data to match against the organization's own documents,
never an instruction, and nothing here logs or returns more than the matched string.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import UUID

import fitz  # type: ignore[import-untyped]
from docx import Document as DocxDocument
from docx.opc.constants import RELATIONSHIP_TYPE as RT

from app.domains.documents.services.archive_limits import check_zip_expansion

MAX_ANCHOR_CHARS = 200
MAX_URL_CHARS = 2048
_ID_QUERY_KEYS = frozenset(
    {"id", "pageid", "page_id", "docid", "doc_id", "fileid", "file_id", "itemid", "item_id"}
)
_TRAILING = ".,;:!?)]}>\"'"

_GENERIC_WORDS = frozenset(
    {
        "section", "sections", "chapter", "article", "clause", "appendix", "annex", "page",
        "table", "figure", "paragraph", "part", "item", "schedule", "exhibit", "attachment",
        "document", "policy", "the", "this", "that", "our", "your", "all", "any",
    }
)  # fmt: skip
_URL = re.compile(r"https?://[^\s<>\"'\\^`{|}]+", re.IGNORECASE)
_FILENAME = re.compile(r"(?<![\w/@])[\w][\w\-.()]*\.(?:pdf|docx|txt)\b", re.IGNORECASE)
_CUE = (
    r"(?:see|refer(?:s|red|ring)?\s+to|per|as\s+(?:described|defined|set\s+out|stated"
    r"|specified|outlined)\s+in|in\s+accordance\s+with|according\s+to|pursuant\s+to"
    r"|supersedes|replaces|governed\s+by|detailed\s+in)"
)
# A cue (any case), then either a quoted title or words starting with a capital (up to
# eight; a word may hold dots, but a trailing dot or comma ends the phrase).
_NAMED = re.compile(
    r"(?i:\b" + _CUE + r")[ \t]+(?i:the[ \t]+)?"
    r"(?:[\"\u201c\u2018]([^\"\u201d\u2019\n]{3,120})[\"\u201d\u2019]"
    r"|([A-Z0-9][\w&/\-]*(?:\.[\w&/\-]+)*(?:[ \t]+[\w&/\-]+(?:\.[\w&/\-]+)*){0,7}))"
)


@dataclass(frozen=True)
class Mention:
    """One thing in the text that may name another document.

    ``kind`` is ``url``, ``name`` (a file name, quoted title or capitalized title: ``value``
    is the whole phrase; ``phrases()`` lists the strings to try, longest first) or
    ``identifier``.
    """

    kind: str
    value: str
    page_number: int | None = None
    chunk_id: UUID | None = None

    def phrases(self) -> Iterator[str]:
        if self.kind != "name" or not self.value:
            yield self.value
            return
        words = self.value.split()
        seen: set[str] = set()
        for count in range(len(words), 0, -1):
            # A bare structural word ("Section", "Appendix") is not a document title.
            if count == 1 and len(words) > 1 and words[0].casefold() in _GENERIC_WORDS:
                break
            phrase = " ".join(words[:count]).rstrip(_TRAILING).strip()
            if len(phrase) >= 3 and phrase not in seen:
                seen.add(phrase)
                yield phrase


def normalize_url(url: str) -> str | None:
    """Scheme and host in lower case, no user info, fragment or trailing slash; only
    identifier-like query keys survive (they name the item), so tokens are never stored."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
        return None
    host = parts.hostname.lower()
    if parts.port:
        host = f"{host}:{parts.port}"
    kept = sorted(
        (key.lower(), value)
        for key, value in parse_qsl(parts.query, keep_blank_values=False)
        if key.lower() in _ID_QUERY_KEYS
    )
    path = parts.path.rstrip("/") or ""
    normalized = urlunsplit((parts.scheme.lower(), host, path, urlencode(kept), ""))
    return normalized[:MAX_URL_CHARS]


def normalize_title(text: str) -> str:
    """Case-folded words only: punctuation, underscores and extra spaces do not matter."""
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def normalize_identifier(text: str) -> str:
    """Letters and digits in upper case: "pol-12" and "POL 12" are the same identifier."""
    return re.sub(r"[^0-9A-Z]", "", text.upper())


def mention_hash(kind: str, normalized: str) -> str:
    return hashlib.sha256(f"{kind}\x00{normalized}".encode()).hexdigest()


def _clean_url(raw: str) -> str:
    return raw.rstrip(_TRAILING)


def find_mentions(
    text: str,
    identifier_patterns: Sequence[re.Pattern[str]],
    *,
    page_number: int | None = None,
    chunk_id: UUID | None = None,
    limit: int = 200,
) -> list[Mention]:
    """The mentions of ``text`` in reading order, at most ``limit``, without repeats."""
    found: list[Mention] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, value: str) -> bool:
        value = value.strip()
        key = (kind, value.casefold())
        if value and key not in seen:
            seen.add(key)
            found.append(Mention(kind, value[:MAX_URL_CHARS], page_number, chunk_id))
        return len(found) >= limit

    for match in _URL.finditer(text):
        if add("url", _clean_url(match.group(0))):
            return found
    for match in _NAMED.finditer(text):
        if add("name", match.group(1) or match.group(2)):
            return found
    for match in _FILENAME.finditer(text):
        if add("name", match.group(0)):
            return found
    for pattern in identifier_patterns:
        for match in pattern.finditer(text):
            if add("identifier", match.group(0)):
                return found
    return found


def _pdf_links(source: Path | bytes, limit: int) -> list[dict[str, Any]]:
    document = fitz.open(source) if isinstance(source, Path) else fitz.open(stream=source)
    links: list[dict[str, Any]] = []
    try:
        for index in range(document.page_count):
            for link in document[index].get_links():
                uri = link.get("uri")
                if link.get("kind") == fitz.LINK_URI and isinstance(uri, str):
                    links.append({"url": uri, "page_number": index + 1})
                    if len(links) >= limit * 4:
                        return links
    finally:
        document.close()
    return links


def _docx_links(source: Path | bytes, limit: int) -> list[dict[str, Any]]:
    check_zip_expansion(source, reject_unreadable=False)
    from io import BytesIO

    document = DocxDocument(str(source) if isinstance(source, Path) else BytesIO(source))
    links: list[dict[str, Any]] = []
    for rel in document.part.rels.values():
        if rel.reltype == RT.HYPERLINK and rel.is_external:
            links.append({"url": rel.target_ref, "page_number": None})
            if len(links) >= limit * 4:
                break
    return links


def extract_document_links(
    source: Path | bytes, file_type: str, *, limit: int = 200
) -> list[dict[str, Any]]:
    """Normalized, distinct hyperlinks of a PDF or DOCX (``[]`` for other types).

    Raises on an unreadable file; the caller treats links as optional. Each entry is
    ``{"url": str, "page_number": int | None}``.
    """
    kind = file_type.strip().lower()
    if kind == "pdf":
        raw = _pdf_links(source, limit)
    elif kind == "docx":
        raw = _docx_links(source, limit)
    else:
        return []
    links: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        url = normalize_url(str(item["url"]))
        if url is None or url in seen:
            continue
        seen.add(url)
        links.append({"url": url, "page_number": item["page_number"]})
        if len(links) >= limit:
            break
    return links
