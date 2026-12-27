"""Use of the relations between files in the chat context, without a larger context.

After rerank the context can hold three avoidable mistakes: the same text from two copies of
a file, the old version of a rule next to (or instead of) the current one, and a contract
without its amendment or a ticket without the log attached to it. ``plan_relation_context``
corrects them with the relations of the selected documents. It is pure: the caller reads the
relations and the candidate chunks, and both are already limited to what the reader and the
assistant may use.

1. Copies: a chunk whose text an exact or near copy of its document already gave is left out.
2. Versions: the newest readable version takes the place of an older one. The old text leaves
   only when the two files have one owner or a person set the link (``trusted``): otherwise
   it stays, after the current version, so nobody can hide a document by uploading a "newer"
   one. A question about the old version or about the difference changes nothing.
3. Missing parts: an amendment, an attached file, a linked document, or a document with the
   same number may take the place of the weakest selected chunk, when it covers words of the
   question that the other chunks of its group do not, and at least as well as the chunk it
   replaces. Common words count less (inverse frequency in the retrieved chunks). A question
   that gives a number ("ticket OPS-12") is about the documents with that number: only their
   related documents are considered, and the number counts for them too.

The result never has more tokens than the selected context had, so relations cannot make an
answer more expensive.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace

from app.domains.chat.services.related_document_expansion import (
    RELATED_RETRIEVAL_SOURCE,
    AddedSource,
)
from app.domains.chat.services.retrieved_chunk import RetrievedChunk
from app.domains.chat.services.token_count import count_tokens
from app.domains.documents.extraction.reference_extractor import normalize_title
from app.domains.graph.schemas.document_relation_api import reason_code
from app.domains.graph.schemas.document_relation_reads import RelatedDocument
from app.domains.graph.schemas.document_relations import DocumentRelationType, RelationSource

_COPIES = frozenset({DocumentRelationType.DUPLICATE_OF, DocumentRelationType.NEAR_DUPLICATE_OF})
_VERSIONS = frozenset({DocumentRelationType.SUPERSEDES, DocumentRelationType.VERSION_OF})
# What may complete the context, the strongest first.
_COMPLETING: tuple[DocumentRelationType, ...] = (
    DocumentRelationType.AMENDS,
    DocumentRelationType.PART_OF,
    DocumentRelationType.SHARES_IDENTIFIER,
    DocumentRelationType.REFERENCES,
)
MAX_VERSION_HOPS = 4
MAX_SWAPS = 2
# The best chunks are never given up for a related document.
PROTECTED_CHUNKS = 3
# A current version must cover the question nearly as well as the old text it replaces.
_VERSION_COVER = 0.8
_WORD = re.compile(r"\w+")
_STEM = 6

# Words that ask for an earlier state or for a comparison, in the languages of the app.
_ABOUT_THE_PAST = re.compile(
    r"\b(?:previous(?:ly)?|earlier|former(?:ly)?|old(?:er)?|outdated|superseded|histor(?:y|ical)"
    r"|chang(?:e|ed|es)|differen(?:ce|t|ces)|compar(?:e|ed|ison)"
    r"|früher\w*|vorherig\w*|alte[nrs]?|ältere\w*|geändert|änderung\w*|unterschied\w*|vergleich\w*"
    r"|anterior(?:es|mente)?|antigu[oa]s?|cambi(?:o|ó|os|ado|ar)|diferencias?|compara\w*"
    r"|ancien(?:ne|nes|s)?|précédent\w*|antérieur\w*|modifi(?:é|ée|cation)\w*|différence\w*"
    r"|السابق\w*|القديم\w*|تغير\w*|الفرق|مقارنة|قبلی|قدیمی|پیشین|تغییر\w*|تفاوت|مقایسه)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class OutdatedSource:
    """A selected document that a newer readable one replaces."""

    document_id: str
    filename: str
    current_document_id: str
    current_filename: str
    removed: bool


@dataclass(frozen=True)
class RelationContext:
    chunks: list[RetrievedChunk]
    sources: list[AddedSource] = field(default_factory=list)
    outdated: list[OutdatedSource] = field(default_factory=list)
    copies_removed: int = 0

    @property
    def changed(self) -> bool:
        return bool(self.sources or self.outdated or self.copies_removed)


@dataclass(frozen=True)
class Successor:
    """The newest readable version of a selected document."""

    related: RelatedDocument
    trusted: bool


def is_newer(related: RelatedDocument) -> bool:
    return related.relation_type in _VERSIONS and related.direction == "in"


def is_trusted(related: RelatedDocument) -> bool:
    """One owner on both sides, or a person set the link."""
    explicit = (
        related.relation_type is DocumentRelationType.SUPERSEDES
        and related.source == RelationSource.METADATA.value
    )
    return explicit or bool(related.properties.get("same_owner"))


def completing(relations: Sequence[RelatedDocument]) -> list[RelatedDocument]:
    """Relations to documents that may complete the context, the strongest type first."""
    wanted = [r for r in relations if r.relation_type in _COMPLETING]
    return sorted(wanted, key=lambda r: (_COMPLETING.index(r.relation_type), -r.score))


def exact_copies(document: str, relations: Mapping[str, Sequence[RelatedDocument]]) -> list[str]:
    return [
        r.document_id
        for r in relations.get(document, ())
        if r.relation_type is DocumentRelationType.DUPLICATE_OF
    ]


def successors(
    documents: Sequence[str], relations: Mapping[str, Sequence[RelatedDocument]]
) -> dict[str, Successor]:
    """The end of each document's chain of newer versions; trusted when every step is.

    Only one of several exact copies is part of a chain, so the relations of the copies count
    as the document's own.
    """
    found: dict[str, Successor] = {}
    for document in documents:
        same, trusted, seen = [document, *exact_copies(document, relations)], True, {document}
        for _hop in range(MAX_VERSION_HOPS):
            seen.update(same)
            steps = [
                r
                for at in same
                for r in relations.get(at, ())
                if is_newer(r) and r.document_id not in seen
            ]
            if not steps:
                break
            step = max(steps, key=lambda r: (is_trusted(r), r.score))
            trusted = trusted and is_trusted(step)
            same = [step.document_id, *exact_copies(step.document_id, relations)]
            found[document] = Successor(step, trusted)
    return found


def _stems(text: str) -> set[str]:
    words = _WORD.findall(normalize_title(text) or "")
    return {word[:_STEM] for word in words if len(word) > 1}


class _Question:
    """How much of the question's meaning a text covers."""

    def __init__(self, text: str, pool: Sequence[RetrievedChunk]) -> None:
        texts = [_stems(chunk.text) for chunk in pool]
        self.weights = {
            stem: math.log((len(texts) + 1) / (sum(stem in t for t in texts) + 0.5))
            for stem in _stems(text)
        }

    def stems(self, text: str) -> set[str]:
        return _stems(text) & self.weights.keys()

    def weight(self, stems: set[str]) -> float:
        return sum(self.weights[stem] for stem in stems)

    def of(self, chunk: RetrievedChunk) -> float:
        return self.weight(self.stems(chunk.text))


def _version_words(filename: str) -> set[str]:
    stem = filename.rpartition(".")[0] or filename
    return {word for word in _WORD.findall(stem.casefold()) if any(c.isdigit() for c in word)}


def asks_for_old_version(question: str, old: str, new: str) -> bool:
    """The question names the past, or the version or year only the old file name has."""
    if _ABOUT_THE_PAST.search(question):
        return True
    asked = set(_WORD.findall(question.casefold()))
    only_old = _version_words(old) - _version_words(new)
    # "v1" in the name, "version 1" in the question.
    only_old |= {word[1:] for word in only_old if word[0] == "v" and word[1:].isdigit()}
    return bool(asked & only_old)


class _Plan:
    def __init__(self, question: str, selected: Sequence[RetrievedChunk]) -> None:
        self.question = question
        self.chunks = list(selected)
        self.budget = sum(count_tokens(chunk.text) for chunk in selected)
        self.sources: dict[str, AddedSource] = {}
        self.outdated: list[OutdatedSource] = []
        self.copies = 0

    def tokens(self) -> int:
        return sum(count_tokens(chunk.text) for chunk in self.chunks)

    def add_source(
        self, chunk: RetrievedChunk, seed: str, related: RelatedDocument, *, successor: bool
    ) -> None:
        document = str(chunk.document_id)
        known = self.sources.get(document)
        chunk_ids = (*(known.chunk_ids if known else ()), str(chunk.chunk_id))
        self.sources[document] = AddedSource(
            document_id=document,
            filename=chunk.filename,
            related_to_document_id=seed,
            relation_type=related.relation_type.value,
            reason=reason_code(related.relation_type, related.direction),
            chunk_ids=chunk_ids,
            successor=successor,
        )

    # 1. copies

    def drop_copies(self, relations: Mapping[str, Sequence[RelatedDocument]]) -> None:
        kept: list[RetrievedChunk] = []
        for chunk in self.chunks:
            document = str(chunk.document_id)
            copies = {
                r.document_id for r in relations.get(document, ()) if r.relation_type in _COPIES
            }
            text = " ".join(chunk.text.split())
            if any(
                str(other.document_id) in copies and " ".join(other.text.split()) == text
                for other in kept
            ):
                self.copies += 1
            else:
                kept.append(chunk)
        self.chunks = kept

    # 2. versions

    def prefer_current(
        self,
        current: Mapping[str, Successor],
        candidates: Mapping[str, Sequence[RetrievedChunk]],
        names: Mapping[str, str],
        cover: _Question,
    ) -> None:
        for old, successor in current.items():
            new = successor.related.document_id
            old_name, new_name = names.get(old, ""), names.get(new, "")
            if asks_for_old_version(self.question, old_name, new_name):
                continue
            removed = self._replace(old, successor, candidates.get(new, ()), cover)
            if removed is not None:
                self.outdated.append(OutdatedSource(old, old_name, new, new_name, removed))

    def _replace(
        self,
        old: str,
        successor: Successor,
        candidates: Sequence[RetrievedChunk],
        cover: _Question,
    ) -> bool | None:
        """Put the current version first; ``True``: the old text left. ``None``: unchanged."""
        new = successor.related.document_id
        old_chunks = [c for c in self.chunks if str(c.document_id) == old]
        if not old_chunks:
            return None
        at = self.chunks.index(old_chunks[0])
        rest = [c for c in self.chunks if str(c.document_id) != old]
        have = [c for c in rest if str(c.document_id) == new]
        wanted = max(cover.of(c) for c in old_chunks)
        added: RetrievedChunk | None = None
        # A chunk of the current version that is here already may be another passage of it.
        fits = any(cover.of(c) >= _VERSION_COVER * wanted for c in have)
        if not fits:
            added = next(
                (
                    c
                    for c in candidates
                    if cover.of(c) >= _VERSION_COVER * wanted
                    and all(c.chunk_id != other.chunk_id for other in have)
                ),
                None,
            )
        if added is None and not have:
            return False  # nothing to put first; the reader is still told
        news = [*have]
        if added is not None:
            news.append(replace(added, retrieval_source=RELATED_RETRIEVAL_SOURCE))
        first = min([at, *(self.chunks.index(c) for c in have)])
        others = [c for c in rest if c not in have]
        before = [c for c in self.chunks[:first] if c in others]
        after = [c for c in others if c not in before]
        removed = successor.trusted and (fits or added is not None)
        chunks = [*before, *news, *after, *([] if removed else old_chunks)]
        while sum(count_tokens(c.text) for c in chunks) > self.budget:
            weakest = next(
                (c for c in reversed(chunks) if c not in news and c not in old_chunks), None
            )
            if weakest is None:
                return False
            chunks.remove(weakest)
        self.chunks = chunks
        if added is not None:
            self.add_source(added, old, successor.related, successor=True)
        return removed

    # 3. missing parts

    def complete(
        self,
        relations: Mapping[str, Sequence[RelatedDocument]],
        candidates: Mapping[str, Sequence[RetrievedChunk]],
        cover: _Question,
        numbers: Sequence[str],
        limit: int,
    ) -> None:
        holders = [c for c in self.chunks if _holds(c, numbers)]
        seeds = _documents(holders) or _documents(self.chunks)[:PROTECTED_CHUNKS]
        # What a seed is related to belongs to its group and is never given up for another.
        group = {seed: {seed} for seed in seeds}
        for seed in seeds:
            group[seed].update(r.document_id for r in completing(relations.get(seed, ())))
        swaps = 0
        for seed in seeds:
            for related in completing(relations.get(seed, ())):
                if swaps >= MAX_SWAPS:
                    return
                if related.document_id in _documents(self.chunks):
                    continue
                chunk = max(candidates.get(related.document_id, ()), key=cover.of, default=None)
                if chunk is None or not self._adds(chunk, group[seed], cover):
                    continue
                kept = set().union(*group.values())
                room = self._room_for(chunk, kept, cover, numbers if holders else (), limit)
                if room is None:
                    continue
                self.chunks = [*room, replace(chunk, retrieval_source=RELATED_RETRIEVAL_SOURCE)]
                self.add_source(chunk, seed, related, successor=False)
                swaps += 1

    def _adds(self, chunk: RetrievedChunk, group: set[str], cover: _Question) -> bool:
        """The chunk covers a word of the question that its group does not cover yet."""
        known = {
            stem
            for other in self.chunks
            if str(other.document_id) in group
            for stem in cover.stems(other.text)
        }
        return cover.weight(cover.stems(chunk.text) - known) > 0

    def _room_for(
        self,
        chunk: RetrievedChunk,
        kept: set[str],
        cover: _Question,
        numbers: Sequence[str],
        limit: int,
    ) -> list[RetrievedChunk] | None:
        """The context with room for ``chunk``, or ``None`` when it is not worth it."""
        free = self.budget - self.tokens() - count_tokens(chunk.text)
        if len(self.chunks) < limit and free >= 0:
            return self.chunks
        protected = PROTECTED_CHUNKS if not numbers else 1
        for weakest in reversed(self.chunks[protected:]):
            if str(weakest.document_id) in kept or free + count_tokens(weakest.text) < 0:
                continue
            # With a number in the question the weakest chunk is about another number.
            if numbers or cover.of(chunk) >= cover.of(weakest):
                return [c for c in self.chunks if c is not weakest]
        return None


def _documents(chunks: Sequence[RetrievedChunk]) -> list[str]:
    return list(dict.fromkeys(str(chunk.document_id) for chunk in chunks))


def _holds(chunk: RetrievedChunk, numbers: Sequence[str]) -> bool:
    text = f"{chunk.filename} {chunk.text}".casefold()
    return any(
        re.search(rf"(?<!\w){re.escape(number.casefold())}(?!\w)", text) for number in numbers
    )


def plan_relation_context(
    question: str,
    *,
    selected: Sequence[RetrievedChunk],
    retrieved: Sequence[RetrievedChunk],
    relations: Mapping[str, Sequence[RelatedDocument]],
    candidates: Mapping[str, Sequence[RetrievedChunk]],
    names: Mapping[str, str],
    numbers: Sequence[str] = (),
) -> RelationContext:
    """The corrected context (see the module docstring); ``numbers``: those of the question."""
    plan = _Plan(question, selected)
    cover = _Question(question, retrieved or selected)
    current = successors(_documents(selected), relations)
    plan.prefer_current(current, candidates, names, cover)
    plan.drop_copies(relations)
    plan.complete(relations, candidates, cover, numbers, len(selected))
    return RelationContext(
        chunks=plan.chunks,
        sources=list(plan.sources.values()),
        outdated=plan.outdated,
        copies_removed=plan.copies,
    )


def wanted_documents(
    documents: Sequence[str],
    relations: Mapping[str, Sequence[RelatedDocument]],
    limit: int,
) -> list[str]:
    """Documents whose chunks the plan may need, the current versions first."""
    current = [s.related.document_id for s in successors(documents, relations).values()]
    parts = [r.document_id for doc in documents for r in completing(relations.get(doc, ()))]
    wanted = dict.fromkeys([*current, *parts])
    return [doc for doc in wanted if doc not in set(documents) or doc in current][:limit]
