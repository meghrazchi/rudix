"""``SIMILAR_TO`` relations from document vectors (R14-06).

The builder stores the document's mean chunk vector (``DocumentVectorRepository``) and
searches the organization's other document vectors. A neighbour counts when its score
reaches ``GRAPH_SIMILAR_MIN_SCORE`` and it is among the document's ``GRAPH_SIMILAR_TOP_K``
best, or among the next ``top_k x (factor - 1)`` and the document is in its own top k. The
second rule keeps the symmetric edge set the same whichever side syncs, so two documents
do not delete each other's edge. Neighbours are checked against Postgres inside the
organization (a deleted or foreign document never becomes an endpoint).

When the vector changed (new, re-embedded, other generation) the document's previous and
new neighbours are queued for a debounced re-sync, so their top-k lists are rebuilt.
Neighbours' syncs leave their own vector unchanged and queue nothing: no cascade. A
document without vectors loses its point and its edges.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.graph.relation_events import request_relation_sync
from app.core.config import settings
from app.domains.graph.repositories.document_vector_repository import (
    DocumentVectorRepository,
    Neighbour,
)
from app.domains.graph.schemas.document_relations import (
    DocumentRelation,
    DocumentRelationType,
    RelationSource,
)
from app.domains.graph.services.relation_builders._common import INACTIVE_STATUSES
from app.models.document import Document


class SimilarBuilder:
    name = "similar"
    relation_types = (DocumentRelationType.SIMILAR_TO,)

    def __init__(self, vectors: DocumentVectorRepository | None = None) -> None:
        self._vectors = vectors or DocumentVectorRepository()

    async def build(self, session: AsyncSession, document: Document) -> Sequence[DocumentRelation]:
        if not settings.graph_similarity_enabled:
            return []
        org = document.organization_id
        mean = await self._vectors.mean_vector(organization_id=org, document_id=document.id)
        stored = await self._vectors.get_stored(organization_id=org, document_id=document.id)
        if mean is None:
            previous = await self._neighbour_ids(document) if stored else []
            await self._vectors.delete(organization_id=org, document_id=document.id)
            await self._refresh(session, previous)
            return []
        changed = (
            stored is None
            or stored.vector_hash != mean.vector_hash
            or stored.generation != mean.generation
        )
        previous = await self._neighbour_ids(document) if changed and stored else []
        if changed:
            await self._vectors.upsert(organization_id=org, document_id=document.id, mean=mean)

        top_k = int(settings.graph_similar_top_k)
        min_score = float(settings.graph_similar_min_score)
        candidates = await self._vectors.neighbours(
            organization_id=org,
            document_id=document.id,
            limit=top_k * int(settings.graph_similar_candidate_factor),
            min_score=min_score,
        )
        active = await self._active_ids(session, document, [c.document_id for c in candidates])
        valid = [c for c in candidates if c.document_id in active]
        kept = valid[:top_k] + await self._mutual(document, valid[top_k:], top_k, min_score)
        if changed:
            await self._refresh(session, [*previous, *(c.document_id for c in valid)])
        return [self._relation(document, c) for c in kept]

    async def _neighbour_ids(self, document: Document) -> list[UUID]:
        found = await self._vectors.neighbours(
            organization_id=document.organization_id,
            document_id=document.id,
            limit=int(settings.graph_similar_top_k) * int(settings.graph_similar_candidate_factor),
            min_score=float(settings.graph_similar_min_score),
        )
        return [n.document_id for n in found]

    async def _mutual(
        self, document: Document, rest: list[Neighbour], top_k: int, min_score: float
    ) -> list[Neighbour]:
        """Neighbours past the top k whose own top k holds the document."""
        if not rest:
            return []
        lists = await self._vectors.neighbours_of_many(
            organization_id=document.organization_id,
            document_ids=[n.document_id for n in rest],
            limit=top_k,
            min_score=min_score,
        )
        return [
            n
            for n, theirs in zip(rest, lists, strict=True)
            if any(hit.document_id == document.id for hit in theirs)
        ]

    @staticmethod
    async def _active_ids(session: AsyncSession, document: Document, ids: list[UUID]) -> set[UUID]:
        if not ids:
            return set()
        rows = await session.execute(
            select(Document.id).where(
                Document.id.in_(ids),
                Document.organization_id == document.organization_id,
                Document.status.not_in(INACTIVE_STATUSES),
            )
        )
        return set(rows.scalars().all())

    @staticmethod
    async def _refresh(session: AsyncSession, ids: list[UUID]) -> None:
        if ids:
            await request_relation_sync(session, ids, reason="similarity_changed")

    @staticmethod
    def _relation(document: Document, neighbour: Neighbour) -> DocumentRelation:
        score = round(min(max(neighbour.score, 0.0), 1.0), 4)
        return DocumentRelation(
            organization_id=str(document.organization_id),
            relation_type=DocumentRelationType.SIMILAR_TO,
            from_id=str(document.id),
            to_id=str(neighbour.document_id),
            source=RelationSource.SIMILARITY,
            confidence=score,
            properties={"score": score},
        )
