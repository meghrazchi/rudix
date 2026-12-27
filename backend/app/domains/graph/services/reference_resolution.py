"""Match mentions to the organization's documents (R14-05).

``TargetIndex`` is built from the organization's documents (id and file name only) and the
link map of the repository. A name mention is matched, for each phrase from the longest
down, by file name, then exact title (the file name without its extension), then
normalized title; the first tier with a hit wins. An identifier is matched against the
identifiers a document is named after, a link against the source URLs. A title also finds the
document whose name adds only a version ("Policy" finds "Policy v2.pdf"). One hit is an
exact match with the confidence of its kind; several hits are candidates with a low
confidence that is never traversed until an admin approves one.

Document text is untrusted: this module only compares strings and returns document ids.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import PurePath

from app.domains.documents.extraction.document_names import (
    canonical_url,
    identifiers_in,
    version_of_name,
)
from app.domains.documents.extraction.reference_extractor import (
    MAX_ANCHOR_CHARS,
    Mention,
    mention_hash,
    normalize_identifier,
    normalize_title,
    normalize_url,
)
from app.models.document_reference import ReferenceMatchKind

# Confidence of one exact match per kind, of a candidate among several, and of a match an
# admin approved (rows keep the higher of their own and this).
CONFIDENCE: dict[str, float] = {
    ReferenceMatchKind.url.value: 0.95,
    ReferenceMatchKind.filename.value: 0.9,
    ReferenceMatchKind.exact_title.value: 0.9,
    ReferenceMatchKind.identifier.value: 0.85,
    ReferenceMatchKind.normalized_title.value: 0.75,
}
CANDIDATE_CONFIDENCE = 0.4
APPROVED_CONFIDENCE = 0.9
UTILITY_CONFIDENCE = 0.7
MAX_CANDIDATES_PER_MENTION = 5


@dataclass(frozen=True)
class TargetDoc:
    id: str
    filename: str
    # Titles besides the file name (the item's title in its source), and its own numbers.
    titles: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()


@dataclass(frozen=True)
class Match:
    """A mention and the documents it names (sorted ids, at most the candidate cap)."""

    mention: Mention
    kind: str
    anchor: str
    mention_hash: str
    targets: tuple[str, ...]
    total: int = 0  # matches before the cap (0: unset, the targets are all of them)
    hits: tuple[str, ...] = ()  # every match, for telling versions of one document apart

    @property
    def exact(self) -> bool:
        return len(self.targets) == 1

    @property
    def count(self) -> int:
        return max(self.total, len(self.targets))


@dataclass
class TargetIndex:
    documents: Sequence[TargetDoc]
    identifier_patterns: Sequence[re.Pattern[str]] = ()
    urls: dict[str, set[str]] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._filename: dict[str, set[str]] = {}
        self._stem: dict[str, set[str]] = {}
        self._title: dict[str, set[str]] = {}
        self._family: dict[str, set[str]] = {}
        self._identifier: dict[str, set[str]] = {}
        for doc in self.documents:
            stem = PurePath(doc.filename).stem
            self._filename.setdefault(doc.filename.casefold(), set()).add(doc.id)
            self._stem.setdefault(stem, set()).add(doc.id)
            for title in (stem, *doc.titles):
                self._title.setdefault(normalize_title(title), set()).add(doc.id)
                self._family.setdefault(version_of_name(title).family, set()).add(doc.id)
            for found in (
                *doc.identifiers,
                *identifiers_in(doc.filename, self.identifier_patterns),
                *(i for t in doc.titles for i in identifiers_in(t, self.identifier_patterns)),
            ):
                self._identifier.setdefault(normalize_identifier(found), set()).add(doc.id)

    def _name(self, phrase: str) -> tuple[str, set[str]] | None:
        tiers = (
            (ReferenceMatchKind.filename.value, self._filename, phrase.casefold()),
            (ReferenceMatchKind.exact_title.value, self._stem, phrase),
            (ReferenceMatchKind.normalized_title.value, self._title, normalize_title(phrase)),
            (ReferenceMatchKind.normalized_title.value, self._family, normalize_title(phrase)),
        )
        for kind, table, key in tiers:
            if key and (ids := table.get(key)):
                return kind, ids
        return None

    def _file(self, phrase: str) -> tuple[str, set[str]] | None:
        ids = self._filename.get(phrase.casefold())
        return (ReferenceMatchKind.filename.value, ids) if ids else None

    def resolve(self, mention: Mention) -> Match | None:
        """The documents a mention names, or ``None`` when it names none of them."""
        if mention.kind == "url":
            normalized = normalize_url(mention.value)
            ids = self.urls.get(canonical_url(mention.value) or "")
            if not normalized or not ids:
                return None
            return _match(mention, ReferenceMatchKind.url.value, normalized, normalized, ids)
        if mention.kind == "identifier":
            key = normalize_identifier(mention.value)
            ids = self._identifier.get(key)
            if not key or not ids:
                return None
            return _match(mention, ReferenceMatchKind.identifier.value, mention.value, key, ids)
        for phrase in mention.phrases():
            hit = self._file(phrase) if mention.kind == "file" else self._name(phrase)
            if hit is not None:
                kind, ids = hit
                return _match(mention, kind, phrase, normalize_title(phrase), ids)
        return None


def _match(mention: Mention, kind: str, anchor: str, normalized: str, ids: set[str]) -> Match:
    return Match(
        mention=mention,
        kind=kind,
        anchor=(mention.anchor or anchor)[:MAX_ANCHOR_CHARS],
        mention_hash=mention_hash("name" if mention.kind == "file" else mention.kind, normalized),
        targets=tuple(sorted(ids)[:MAX_CANDIDATES_PER_MENTION]),
        total=len(ids),
        hits=tuple(sorted(ids)),
    )
