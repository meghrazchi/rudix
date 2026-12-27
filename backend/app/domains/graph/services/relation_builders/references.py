"""``REFERENCES`` relations from what a document says about other documents (R14-05).

A scan reads the document's stored hyperlinks, the links its source records (a ticket that
blocks another one) and its text chunks (capped). It finds links, file names, quoted titles,
titles after a cue ("see", "refer to") and identifiers, and matches them to documents of the
same organization (``reference_resolution``). A title in plain prose is found through the
first two words of the names (``title_phrases``). The result is stored in ``document_references``:

- one exact match is ``resolved`` and becomes an edge from this document to the target;
- several matches that are versions or copies of one document mean the current one;
- other several matches are ``pending`` candidates with low confidence; an admin approves one
  (it becomes an edge) or rejects it (it never comes back);
- with ``GRAPH_REFERENCE_UTILITY_RESOLUTION`` the organization's utility model may pick
  among candidates (``resolved`` with kind ``utility`` and a lower confidence);
- a row with an ``intent`` ("replaces", "amends") becomes ``SUPERSEDES`` or ``AMENDS``
  instead (``stated``, ``versions``).

The scan also writes the document's link keys: its names and what it mentions. Mentions are
matched through that index, and when the document gets a new name, the documents that already
mention it are synced again, so the order of the uploads does not matter.

Each edge belongs to its source document (``outgoing_only``): the builder returns the
document's outgoing edges only, at most ``GRAPH_RELATIONS_MAX_PER_BUILDER`` of them,
strongest first. Edges into the document come from the scans of other documents and are
written and deleted by their syncs, so a document cited by many others never loses its own
references to them, and its sync never deletes an incoming edge a cap left out. When the
document itself is deleted, its sync removes the edges in both directions.
No model call unless the utility option is on; the text is never logged or stored beyond a
200 character anchor.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.graph.relation_events import request_relation_sync
from app.core.config import settings
from app.domains.documents.extraction.document_names import (
    canonical_url,
    is_document_number,
    version_of_name,
)
from app.domains.documents.extraction.reference_extractor import (
    Mention,
    find_mentions,
    normalize_title,
)
from app.domains.documents.extraction.title_phrases import title_phrases, title_start
from app.domains.graph.repositories.document_reference_repository import (
    ChunkText,
    DesiredReference,
    DocumentReferenceRepository,
)
from app.domains.graph.repositories.link_key_repository import LinkKeyRepository
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.link_keys import (
    LinkKey,
    SourceItem,
    key_hash,
    mention_keys,
    metadata_mentions,
    name_keys,
    titles_of,
)
from app.domains.graph.services.reference_resolution import (
    CANDIDATE_CONFIDENCE,
    CONFIDENCE,
    UTILITY_CONFIDENCE,
    Match,
    TargetDoc,
    TargetIndex,
)
from app.domains.graph.services.reference_utility import ReferenceUtilityResolver
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES, cap
from app.models.document import Document
from app.models.document_reference import (
    DocumentReference,
    ReferenceMatchKind,
    ReferenceStatus,
)
from app.models.document_relation import LinkKind, LinkRole

# Distinct beginnings of possible titles looked up for one document.
_MAX_TITLE_STARTS = 5000

UtilityFactory = Callable[[UUID], ReferenceUtilityResolver]


def _default_utility(organization_id: UUID) -> ReferenceUtilityResolver:
    from app.db.session import SessionLocal

    return ReferenceUtilityResolver(organization_id, SessionLocal)


def identifier_patterns() -> list[re.Pattern[str]]:
    return [re.compile(p) for p in settings.graph_reference_identifier_patterns]


class ReferencesBuilder:
    name = "references"
    relation_types = (DocumentRelationType.REFERENCES,)
    outgoing_only = True

    def __init__(
        self,
        *,
        repository: DocumentReferenceRepository | None = None,
        utility_factory: UtilityFactory | None = None,
        link_keys: LinkKeyRepository | None = None,
    ) -> None:
        self._link_keys = link_keys or LinkKeyRepository()
        self._repository = repository or DocumentReferenceRepository()
        self._utility_factory = utility_factory or _default_utility

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        organization_id = document.organization_id
        patterns = identifier_patterns()
        item = await self._link_keys.source_item(session, document)
        names = name_keys(document.filename, document.source, item, patterns)
        mentions: list[Mention] = []
        if settings.graph_references_enabled:
            found = await self._mentions(session, document, item, patterns)
            mentions = _about_others(found, {key.key_hash for key in names})
        mentioned = mention_keys(mentions)
        await self._link_keys.replace(session, document, LinkRole.mention, mentioned)
        new_names = await self._link_keys.replace(session, document, LinkRole.name, names)
        await self._sync_mentioning(session, document, new_names, item)
        if not settings.graph_references_enabled:
            return []
        hashes = [key.key_hash for key in mentioned]
        desired = await self._resolve(session, document, mentions, hashes) if mentions else []
        await self._repository.replace_for_source(session, organization_id, document.id, desired)
        rows = await self._repository.outgoing_edge_rows(
            session, organization_id, document.id, inactive=INACTIVE_STATUSES
        )
        return cap(_relations(str(organization_id), rows))

    async def _sync_mentioning(
        self,
        session: AsyncSession,
        document: Document,
        new_names: set[LinkKey],
        item: SourceItem | None,
    ) -> None:
        """Documents that already name this one are matched again."""
        limit = int(settings.graph_relations_event_max_documents)
        waiting = await self._link_keys.documents_with(
            session,
            document.organization_id,
            [key.key_hash for key in new_names],
            LinkRole.mention,
            exclude_id=document.id,
            limit=limit,
        )
        if any(key.kind is LinkKind.title_start for key in new_names):
            titles = titles_of(document.filename, item)
            names = {n for t in titles for n in (normalize_title(t), version_of_name(t).family)}
            waiting += await self._link_keys.documents_that_write(
                session,
                document.organization_id,
                sorted(name for name in names if title_start(name)),
                exclude_id=document.id,
                limit=limit,
            )
        if waiting:
            await request_relation_sync(session, list(dict.fromkeys(waiting)), reason="new_name")

    async def _mentions(
        self,
        session: AsyncSession,
        document: Document,
        item: SourceItem | None,
        patterns: list[re.Pattern[str]],
    ) -> list[Mention]:
        limit = int(settings.graph_reference_max_mentions)
        mentions = metadata_mentions(item, patterns) if item is not None else []
        mentions += [
            Mention("url", link["url"], link.get("page_number"))
            for link in (document.reference_links or [])
            if isinstance(link, dict) and isinstance(link.get("url"), str)
        ]
        mentions = mentions[:limit]
        chunks = await self._repository.chunk_texts(
            session, document.id, max_chars=int(settings.graph_reference_max_text_chars)
        )
        for chunk in chunks:
            if len(mentions) >= limit:
                break
            mentions.extend(
                find_mentions(
                    chunk.text,
                    patterns,
                    page_number=chunk.page_number,
                    chunk_id=chunk.chunk_id,
                    limit=limit - len(mentions),
                )
            )
        mentions += await self._titles_in_prose(session, document, chunks, limit - len(mentions))
        return [m for m in mentions if m.kind != "identifier" or is_document_number(m.value)]

    async def _titles_in_prose(
        self, session: AsyncSession, document: Document, chunks: list[ChunkText], limit: int
    ) -> list[Mention]:
        """Capitalized phrases that begin like the name of a document of the organization."""
        phrases: dict[str, list[Mention]] = {}
        for chunk in chunks:
            for start, mention in title_phrases(
                chunk.text, page_number=chunk.page_number, chunk_id=chunk.chunk_id
            ):
                digest = key_hash(LinkKind.title_start, start)
                if digest in phrases or len(phrases) < _MAX_TITLE_STARTS:
                    phrases.setdefault(digest, []).append(mention)
        known = await self._link_keys.names_with(session, document.organization_id, phrases)
        distinct = {
            (mention.value, mention.intent, mention.capitals): mention
            for digest in phrases
            if digest in known
            for mention in reversed(phrases[digest])
        }
        return list(distinct.values())[: max(0, limit)]

    async def _index(
        self,
        session: AsyncSession,
        document: Document,
        mentions: list[Mention],
        hashes: list[str],
    ) -> TargetIndex:
        org = document.organization_id
        docs: list[TargetDoc] = []
        if any(m.kind != "url" for m in mentions):
            docs = await self._repository.load_targets(
                session,
                org,
                exclude_id=document.id,
                inactive=INACTIVE_STATUSES,
                limit=int(settings.graph_reference_max_index_documents),
                hashes=hashes,
            )
        urls = {u for m in mentions if m.kind == "url" and (u := canonical_url(m.value))}
        linked = (
            await self._repository.load_url_targets(
                session,
                org,
                exclude_id=document.id,
                inactive=INACTIVE_STATUSES,
                urls=urls,
                limit=int(settings.graph_reference_max_index_documents),
            )
            if urls
            else {}
        )
        return TargetIndex(docs, identifier_patterns(), linked)

    async def _resolve(
        self,
        session: AsyncSession,
        document: Document,
        mentions: list[Mention],
        hashes: list[str],
    ) -> list[DesiredReference]:
        index = await self._index(session, document, mentions, hashes)
        existing = await self._repository.for_source(session, document.id)
        by_hash: dict[str, list[DocumentReference]] = {}
        for row in existing:
            by_hash.setdefault(row.mention_hash, []).append(row)
        matches: dict[str, Match] = {}
        for mention in mentions:
            match = index.resolve(mention)
            if match is None:
                continue
            known = matches.get(match.mention_hash)
            # "Replaces X" says more than the "X" a title page or a footer repeats.
            if known is None or (known.mention.intent is None and mention.intent is not None):
                matches[match.mention_hash] = match
        calls_left = int(settings.graph_reference_utility_max_calls)
        utility = (
            self._utility_factory(document.organization_id)
            if settings.graph_reference_utility_resolution
            else None
        )
        desired: list[DesiredReference] = []
        for match in matches.values():
            if not match.exact:
                match = await self._current(session, document, match)
            kept = by_hash.get(match.mention_hash, [])
            chosen: str | None = None
            if utility is not None and not match.exact and calls_left > 0 and not kept:
                calls_left -= 1
                chosen = await self._utility_choice(utility, index, match)
            elif utility is not None and not match.exact:
                chosen = _earlier_utility_choice(kept, match)
            desired.extend(_desired(match, chosen))
        return desired

    async def _current(self, session: AsyncSession, document: Document, match: Match) -> Match:
        """A name shared by the versions of one document means the current version."""
        current = await self._repository.current_of(session, document.organization_id, match.hits)
        return match if current is None else replace(match, targets=(current,), total=1)

    async def _utility_choice(
        self, utility: ReferenceUtilityResolver, index: TargetIndex, match: Match
    ) -> str | None:
        names = {doc.id: doc.filename for doc in index.documents}
        ordered = [t for t in match.targets if t in names]
        if len(ordered) < 2:
            return None
        picked = await utility.pick(match.anchor, [names[t] for t in ordered])
        return None if picked is None else ordered[picked]


def _about_others(mentions: list[Mention], own: set[str]) -> list[Mention]:
    """Mentions that are not the document's own name or number.

    "Policy v2" that writes "Policy" on its title page does not refer to version 1. A sentence
    that says what the document replaces does, even in the document's own words.
    """
    return [
        mention
        for mention in mentions
        if mention.intent is not None
        or own.isdisjoint(key.key_hash for key in mention_keys([mention]))
    ]


def _earlier_utility_choice(kept: list[DocumentReference], match: Match) -> str | None:
    """The target a previous run resolved with the utility model (no second call)."""
    if any(row.status == ReferenceStatus.approved.value for row in kept):
        return None  # an admin's approval replaces the model's pick
    for row in kept:
        if row.match_kind == ReferenceMatchKind.utility.value:
            target = str(row.target_document_id)
            if target in match.targets and row.status == ReferenceStatus.resolved.value:
                return target
    return None


def _desired(match: Match, chosen: str | None) -> list[DesiredReference]:
    mention = match.mention
    out: list[DesiredReference] = []
    for target in match.targets:
        if match.exact:
            kind, confidence, status = match.kind, CONFIDENCE[match.kind], "resolved"
        elif target == chosen:
            kind, confidence, status = "utility", UTILITY_CONFIDENCE, "resolved"
        else:
            kind, confidence, status = match.kind, CANDIDATE_CONFIDENCE, "pending"
        out.append(
            DesiredReference(
                target_id=UUID(target),
                match_kind=kind,
                mention_hash=match.mention_hash,
                anchor=match.anchor,
                page_number=mention.page_number,
                chunk_id=mention.chunk_id,
                confidence=confidence,
                candidate_count=match.count,
                status=status,
                intent=mention.intent,
            )
        )
    return out


def _relations(organization_id: str, rows: list[DocumentReference]) -> list[DocumentRelation]:
    """One relation per (source, target), from the strongest row (rows come strongest first)."""
    best: dict[tuple[UUID, UUID], DocumentReference] = {}
    for row in rows:
        if row.intent is not None:
            continue  # SUPERSEDES or AMENDS says more
        best.setdefault((row.source_document_id, row.target_document_id), row)
    relations: list[DocumentRelation] = []
    for (source, target), row in best.items():
        properties: dict[str, Any] = {"match": row.match_kind}
        if row.anchor:
            properties["anchor"] = row.anchor
        if row.page_number is not None:
            properties["page_number"] = row.page_number
        if row.chunk_id is not None:
            properties["chunk_id"] = str(row.chunk_id)
        if row.status == ReferenceStatus.approved.value:
            properties["reviewed"] = True
        relations.append(
            DocumentRelation(
                organization_id=organization_id,
                relation_type=DocumentRelationType.REFERENCES,
                from_id=str(source),
                to_id=str(target),
                source=(
                    RelationSource.LLM
                    if row.match_kind == ReferenceMatchKind.utility.value
                    else RelationSource.TEXT
                ),
                confidence=row.confidence,
                properties=properties,
            )
        )
    return relations
