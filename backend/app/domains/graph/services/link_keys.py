"""Keys of a document: what it is called and what its text names.

A key is a hash of normalized text, so names and mentions of all documents can be matched
with one index (``document_link_keys``) whichever was uploaded first.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePath
from typing import Any

from app.domains.documents.extraction.document_names import (
    canonical_url,
    identifiers_in,
    version_of_name,
)
from app.domains.documents.extraction.reference_extractor import (
    Mention,
    normalize_identifier,
    normalize_title,
)
from app.domains.documents.extraction.title_phrases import title_start
from app.models.document_relation import LinkKind, LinkRole

MAX_LABEL_CHARS = 64
_MAX_METADATA_LINKS = 50
_REPOSITORY_ISSUE = re.compile(r"([\w.\-]+/[\w.\-]+)#(\d{1,9})")


@dataclass(frozen=True)
class LinkKey:
    role: LinkRole
    kind: LinkKind
    key_hash: str
    label: str | None = None


@dataclass(frozen=True)
class SourceItem:
    """What a connector knows about the document (``ExternalItem``)."""

    title: str
    url: str
    metadata: Mapping[str, Any]


def key_hash(kind: LinkKind, normalized: str) -> str:
    # A family is a title without its version, so both share one space.
    space = LinkKind.document_title if kind is LinkKind.family else kind
    return hashlib.sha256(f"{space.value}\x00{normalized}".encode()).hexdigest()


def _key(role: LinkRole, kind: LinkKind, normalized: str, label: str | None = None) -> LinkKey:
    return LinkKey(role, kind, key_hash(kind, normalized), label)


def titles_of(filename: str, item: SourceItem | None) -> list[str]:
    """The titles a reader may use: the file name without its ending, and the item's title."""
    titles = [PurePath(filename).stem]
    if item is not None and item.title and item.title not in (*titles, filename):
        titles.append(PurePath(item.title).stem if "." in item.title[-6:] else item.title)
    return titles


def own_identifiers(
    filename: str, item: SourceItem | None, patterns: Sequence[re.Pattern[str]]
) -> list[str]:
    names = [*titles_of(filename, item)]
    if item is not None and isinstance(item.metadata.get("issue_key"), str):
        names.insert(0, item.metadata["issue_key"])
    return list(dict.fromkeys(found for name in names for found in identifiers_in(name, patterns)))


def name_keys(
    filename: str,
    source: str | None,
    item: SourceItem | None,
    patterns: Sequence[re.Pattern[str]],
) -> set[LinkKey]:
    keys = {_key(LinkRole.name, LinkKind.filename, filename.casefold())}
    for title in titles_of(filename, item):
        normalized = normalize_title(title)
        if not normalized:
            continue
        keys.add(_key(LinkRole.name, LinkKind.document_title, normalized))
        if start := title_start(title):
            keys.add(_key(LinkRole.name, LinkKind.title_start, start))
        family = version_of_name(title).family
        if family != normalized:
            keys.add(_key(LinkRole.name, LinkKind.family, family))
    for identifier in own_identifiers(filename, item, patterns):
        normalized = normalize_identifier(identifier)
        label = identifier[:MAX_LABEL_CHARS]
        keys.add(_key(LinkRole.name, LinkKind.identifier, normalized, label))
    for url in (source, item.url if item is not None else None):
        if url and (canonical := canonical_url(url)):
            keys.add(_key(LinkRole.name, LinkKind.url, canonical))
    return keys


def mention_keys(mentions: Iterable[Mention]) -> set[LinkKey]:
    keys: set[LinkKey] = set()
    for mention in mentions:
        if mention.kind == "url":
            if canonical := canonical_url(mention.value):
                keys.add(_key(LinkRole.mention, LinkKind.url, canonical))
        elif mention.kind == "identifier":
            normalized = normalize_identifier(mention.value)
            label = mention.value[:MAX_LABEL_CHARS]
            keys.add(_key(LinkRole.mention, LinkKind.identifier, normalized, label))
        else:
            for phrase in mention.phrases():
                keys.add(_key(LinkRole.mention, LinkKind.filename, phrase.casefold()))
                if mention.kind == "name" and (normalized := normalize_title(phrase)):
                    keys.add(_key(LinkRole.mention, LinkKind.document_title, normalized))
    return keys


def _strings(value: object) -> list[str]:
    values = value if isinstance(value, list) else [value]
    return [v for v in values if isinstance(v, str) and v.strip()][:_MAX_METADATA_LINKS]


def metadata_mentions(item: SourceItem, patterns: Sequence[re.Pattern[str]]) -> list[Mention]:
    """Links the source itself records: linked and parent tickets, issues, ticket numbers.

    Connectors store them in ``links`` ("blocks OPS-7"), ``parent_key``, ``issue_keys`` and
    ``references`` ("owner/repository#12", on the host of the item).
    """
    mentions: list[Mention] = []
    for name in ("links", "parent_key", "issue_keys"):
        for text in _strings(item.metadata.get(name)):
            mentions += [
                Mention("identifier", found, anchor=text.strip())
                for found in identifiers_in(text, patterns)
            ]
    host = "/".join(item.url.split("/")[:3])
    for text in _strings(item.metadata.get("references")):
        for repository, number in _REPOSITORY_ISSUE.findall(text):
            url = f"{host}/{repository}/issues/{number}"
            mentions.append(Mention("url", url, anchor=text.strip()))
    return mentions
