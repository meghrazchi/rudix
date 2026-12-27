"""Permission-safe reads of the relations stored in PostgreSQL.

The same three reads as ``DocumentRelationQueries`` (Neo4j), and one for several documents
at once. The same rule holds: every document a read reaches must be in
``allowed_document_ids`` (``None``: the caller may read every document of the organization),
be active, and belong to the organization. The filter is part of each step, so an unreadable
document is neither returned nor walked through, and it never changes a count or an order.
Paths and neighbourhoods are walked level by level, one query per level, with a cap.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable, Iterable, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

from sqlalchemy import or_, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.graph.repositories.document_relation_queries import (
    AllowedIds,
    GraphReadFailed,
    TypeKey,
    clamp_limit,
    effective_min_confidence,
    resolve_types,
)
from app.domains.graph.schemas.document_relation_reads import (
    MAX_NEIGHBOURHOOD_DEPTH,
    MAX_NEIGHBOURHOOD_SEEDS,
    MAX_PATH_HOPS,
    RELATION_TYPE_WEIGHTS,
    DocumentNeighbourhood,
    NeighbourhoodNode,
    RelatedDocument,
    RelationEdge,
    RelationPath,
)
from app.domains.graph.schemas.document_relations import (
    INACTIVE_DOCUMENT_STATUSES,
    DocumentRelationType,
)
from app.models.document import Document
from app.models.document_relation import StoredDocumentRelation as Row

logger = get_logger("graph.repositories.stored_relation_queries")

# Relations read per step; the strongest documents are kept after the permission filter.
_MAX_ROWS = 2000
_MAX_FRONTIER = 200

SessionFactory = Callable[[], Any]


def _uuids(values: Iterable[UUID | str]) -> set[UUID]:
    found: set[UUID] = set()
    for value in values:
        try:
            found.add(UUID(str(value)))
        except ValueError:
            continue
    return found


def _score(row: Row, now: datetime) -> float:
    changed = row.updated_at if row.updated_at.tzinfo else row.updated_at.replace(tzinfo=UTC)
    age = max(0, (now - changed).days)
    weight = RELATION_TYPE_WEIGHTS[DocumentRelationType(row.relation_type)]
    return weight * row.confidence / (1.0 + age / settings.graph_relation_recency_days)


def _edge(row: Row) -> RelationEdge:
    return RelationEdge(
        relation_type=DocumentRelationType(row.relation_type),
        relation_id=str(row.id),
        from_document_id=str(row.from_document_id),
        to_document_id=str(row.to_document_id),
        source=row.source,
        confidence=row.confidence,
    )


class StoredRelationQueries:
    def __init__(self, session_factory: SessionFactory | None = None) -> None:
        self._session_factory = session_factory

    def is_available(self) -> bool:
        return True

    @asynccontextmanager
    async def _session(self, session: AsyncSession | None) -> AsyncIterator[AsyncSession]:
        try:
            if session is not None:
                yield session
                return
            if self._session_factory is None:
                from app.db.session import SessionLocal

                self._session_factory = SessionLocal
            async with self._session_factory() as own:
                yield own
        except (SQLAlchemyError, OSError) as exc:
            logger.warning("graph.stored_relations.read_failed", error_type=type(exc).__name__)
            raise GraphReadFailed("stored_relations") from exc

    async def _touching(
        self,
        session: AsyncSession,
        organization_id: UUID | str,
        documents: set[UUID],
        types: TypeKey,
        allowed: set[UUID] | None,
        min_confidence: float,
    ) -> list[Row]:
        """Relations at one of ``documents`` whose two ends are active and readable."""
        if not documents:
            return []
        organization = UUID(str(organization_id))
        start, end = aliased(Document), aliased(Document)
        wanted = list(documents)
        rows = await session.execute(
            select(Row)
            .join(start, start.id == Row.from_document_id)
            .join(end, end.id == Row.to_document_id)
            .where(
                Row.organization_id == organization,
                start.organization_id == organization,
                end.organization_id == organization,
                start.status.not_in(INACTIVE_DOCUMENT_STATUSES),
                end.status.not_in(INACTIVE_DOCUMENT_STATUSES),
                or_(Row.from_document_id.in_(wanted), Row.to_document_id.in_(wanted)),
                Row.relation_type.in_([t.value for t in types]),
                Row.confidence >= min_confidence,
            )
            .order_by(Row.confidence.desc(), Row.updated_at.desc(), Row.id)
            .limit(_MAX_ROWS)
        )
        return [
            row
            for row in rows.scalars()
            if allowed is None or {row.from_document_id, row.to_document_id} <= allowed
        ]

    async def related_documents(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        limit: int = 20,
        min_confidence: float | None = None,
        session: AsyncSession | None = None,
    ) -> list[RelatedDocument]:
        found = await self.related_to_many(
            organization_id=organization_id,
            document_ids=[document_id],
            types=types,
            allowed_document_ids=allowed_document_ids,
            min_confidence=min_confidence,
            session=session,
        )
        return found.get(str(document_id), [])[: clamp_limit(limit)]

    async def related_to_many(
        self,
        *,
        organization_id: UUID | str,
        document_ids: Sequence[UUID | str],
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        min_confidence: float | None = None,
        session: AsyncSession | None = None,
    ) -> dict[str, list[RelatedDocument]]:
        """Relations of each document, best first (type weight x confidence x recency)."""
        type_key = resolve_types(types)
        seeds = _uuids(document_ids)
        allowed = None if allowed_document_ids is None else _uuids(allowed_document_ids)
        if allowed is not None:
            seeds &= allowed
        async with self._session(session) as db:
            rows = await self._touching(
                db,
                organization_id,
                seeds,
                type_key,
                allowed,
                effective_min_confidence(min_confidence),
            )
        now = datetime.now(UTC)
        found: dict[str, list[RelatedDocument]] = {}
        for row in rows:
            for own, other, direction in (
                (row.from_document_id, row.to_document_id, "out"),
                (row.to_document_id, row.from_document_id, "in"),
            ):
                if own not in seeds:
                    continue
                found.setdefault(str(own), []).append(
                    RelatedDocument(
                        document_id=str(other),
                        relation_type=DocumentRelationType(row.relation_type),
                        relation_id=str(row.id),
                        direction=direction,  # type: ignore[arg-type]
                        source=row.source,
                        confidence=row.confidence,
                        score=round(_score(row, now), 6),
                        updated_at=row.updated_at.isoformat(),
                        properties=dict(row.properties_json or {}),
                    )
                )
        for related in found.values():
            related.sort(key=lambda r: (-r.score, r.document_id, r.relation_type))
        return found

    async def relation_path(
        self,
        *,
        organization_id: UUID | str,
        from_document_id: UUID | str,
        to_document_id: UUID | str,
        max_hops: int = MAX_PATH_HOPS,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        min_confidence: float | None = None,
        session: AsyncSession | None = None,
    ) -> RelationPath | None:
        """The shortest readable path, or ``None`` when there is none within the hops."""
        type_key = resolve_types(types)
        start, end = UUID(str(from_document_id)), UUID(str(to_document_id))
        if start == end:
            raise ValueError("the two documents must differ")
        allowed = None if allowed_document_ids is None else _uuids(allowed_document_ids)
        if allowed is not None and not {start, end} <= allowed:
            return None
        came_by: dict[UUID, tuple[UUID, Row]] = {}
        frontier, seen = {start}, {start}
        async with self._session(session) as db:
            for _hop in range(max(1, min(int(max_hops), MAX_PATH_HOPS))):
                rows = await self._touching(
                    db,
                    organization_id,
                    frontier,
                    type_key,
                    allowed,
                    effective_min_confidence(min_confidence),
                )
                reached: list[UUID] = []
                for row in rows:
                    for own, other in (
                        (row.from_document_id, row.to_document_id),
                        (row.to_document_id, row.from_document_id),
                    ):
                        if own in frontier and other not in seen:
                            seen.add(other)
                            came_by[other] = (own, row)
                            reached.append(other)
                if end in seen:
                    return _path(start, end, came_by)
                frontier = set(reached[:_MAX_FRONTIER])
        return None

    async def neighbourhood(
        self,
        *,
        organization_id: UUID | str,
        document_ids: Sequence[UUID | str],
        depth: int = 1,
        limit: int = 20,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        min_confidence: float | None = None,
        session: AsyncSession | None = None,
    ) -> DocumentNeighbourhood:
        """Readable documents within ``depth`` hops of the readable seeds (bounded)."""
        type_key = resolve_types(types)
        allowed = None if allowed_document_ids is None else _uuids(allowed_document_ids)
        seeds = _uuids(document_ids)
        if allowed is not None:
            seeds &= allowed
        seeds = set(sorted(seeds, key=str)[:MAX_NEIGHBOURHOOD_SEEDS])
        best: dict[UUID, float] = dict.fromkeys(seeds, 1.0)
        hops: dict[UUID, int] = dict.fromkeys(seeds, 0)
        edges: dict[UUID, Row] = {}
        frontier = set(seeds)
        async with self._session(session) as db:
            for hop in range(1, max(1, min(int(depth), MAX_NEIGHBOURHOOD_DEPTH)) + 1):
                rows = await self._touching(
                    db,
                    organization_id,
                    frontier,
                    type_key,
                    allowed,
                    effective_min_confidence(min_confidence),
                )
                reached: dict[UUID, float] = {}
                for row in rows:
                    edges[row.id] = row
                    weight = RELATION_TYPE_WEIGHTS[DocumentRelationType(row.relation_type)]
                    for own, other in (
                        (row.from_document_id, row.to_document_id),
                        (row.to_document_id, row.from_document_id),
                    ):
                        if own in frontier and other not in hops:
                            score = best[own] * weight * row.confidence
                            reached[other] = max(reached.get(other, 0.0), score)
                best.update(reached)
                hops.update(dict.fromkeys(reached, hop))
                ranked = sorted(reached, key=lambda i: (-reached[i], str(i)))
                frontier = set(ranked[:_MAX_FRONTIER])
        found = sorted((i for i in best if i not in seeds), key=lambda i: (-best[i], str(i)))
        kept = found[: clamp_limit(limit)]
        shown = seeds | set(kept)
        return DocumentNeighbourhood(
            seed_document_ids=sorted(str(seed) for seed in seeds),
            nodes=[
                NeighbourhoodNode(document_id=str(i), hops=hops[i], score=round(best[i], 6))
                for i in kept
            ],
            edges=[
                _edge(row)
                for row in sorted(edges.values(), key=lambda row: str(row.id))
                if {row.from_document_id, row.to_document_id} <= shown
            ],
        )


def _path(start: UUID, end: UUID, came_by: dict[UUID, tuple[UUID, Row]]) -> RelationPath:
    documents, relations, at = [end], [], end
    while at != start:
        at, row = came_by[at]
        documents.append(at)
        relations.append(_edge(row))
    return RelationPath(
        document_ids=[str(i) for i in reversed(documents)], relations=relations[::-1]
    )
