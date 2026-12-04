"""``REFERENCES`` relations from what a document says about other documents (R14-05).

A scan reads the document's stored hyperlinks and its text chunks (capped), finds links,
file names, titles after a cue ("see", "refer to") and identifiers, and matches them to
documents of the same organization (``reference_resolution``). The result is stored in
``document_references``:

- one exact match is ``resolved`` and becomes an edge from this document to the target;
- several matches are ``pending`` candidates with low confidence; an admin approves one
  (it becomes an edge) or rejects it (it never comes back);
- with ``GRAPH_REFERENCE_UTILITY_RESOLUTION`` the organization's utility model may pick
  among candidates (``resolved`` with kind ``utility`` and a lower confidence).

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
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.domains.documents.extraction.reference_extractor import (
    Mention,
    find_mentions,
    normalize_url,
)
from app.domains.graph.repositories.document_reference_repository import (
    DesiredReference,
    DocumentReferenceRepository,
)
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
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
    ) -> None:
        self._repository = repository or DocumentReferenceRepository()
        self._utility_factory = utility_factory or _default_utility

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        if not settings.graph_references_enabled:
            return []
        organization_id = document.organization_id
        mentions = await self._mentions(session, document)
        desired = await self._resolve(session, document, mentions) if mentions else []
        await self._repository.replace_for_source(session, organization_id, document.id, desired)
        rows = await self._repository.outgoing_edge_rows(
            session, organization_id, document.id, inactive=INACTIVE_STATUSES
        )
        return cap(_relations(str(organization_id), rows))

    async def _mentions(self, session: AsyncSession, document: Document) -> list[Mention]:
        limit = int(settings.graph_reference_max_mentions)
        mentions = [
            Mention("url", link["url"], link.get("page_number"))
            for link in (document.reference_links or [])
            if isinstance(link, dict) and isinstance(link.get("url"), str)
        ][:limit]
        patterns = identifier_patterns()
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
        return mentions

    async def _index(
        self, session: AsyncSession, document: Document, mentions: list[Mention]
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
            )
        urls = {u for m in mentions if m.kind == "url" and (u := normalize_url(m.value))}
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
        self, session: AsyncSession, document: Document, mentions: list[Mention]
    ) -> list[DesiredReference]:
        index = await self._index(session, document, mentions)
        existing = await self._repository.for_source(session, document.id)
        by_hash: dict[str, list[DocumentReference]] = {}
        for row in existing:
            by_hash.setdefault(row.mention_hash, []).append(row)
        matches: dict[str, Match] = {}
        for mention in mentions:
            match = index.resolve(mention)
            if match is not None:
                matches.setdefault(match.mention_hash, match)
        calls_left = int(settings.graph_reference_utility_max_calls)
        utility = (
            self._utility_factory(document.organization_id)
            if settings.graph_reference_utility_resolution
            else None
        )
        desired: list[DesiredReference] = []
        for match in matches.values():
            kept = by_hash.get(match.mention_hash, [])
            chosen: str | None = None
            if utility is not None and not match.exact and calls_left > 0 and not kept:
                calls_left -= 1
                chosen = await self._utility_choice(utility, index, match)
            elif utility is not None and not match.exact:
                chosen = _earlier_utility_choice(kept, match)
            desired.extend(_desired(match, chosen))
        return desired

    async def _utility_choice(
        self, utility: ReferenceUtilityResolver, index: TargetIndex, match: Match
    ) -> str | None:
        names = {doc.id: doc.filename for doc in index.documents}
        ordered = [t for t in match.targets if t in names]
        if len(ordered) < 2:
            return None
        picked = await utility.pick(match.anchor, [names[t] for t in ordered])
        return None if picked is None else ordered[picked]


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
            )
        )
    return out


def _relations(organization_id: str, rows: list[DocumentReference]) -> list[DocumentRelation]:
    """One relation per (source, target), from the strongest row (rows come strongest first)."""
    best: dict[tuple[UUID, UUID], DocumentReference] = {}
    for row in rows:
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
