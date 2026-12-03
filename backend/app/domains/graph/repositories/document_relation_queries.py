"""Permission-safe reads of the document relationship graph (R14-07).

Three reads, all parameterized, organization-bound, capped by ``LIMIT`` and run with the
``NEO4J_QUERY_TIMEOUT_SECONDS`` timeout (on the query and around the session):

- ``related_documents``: one hop from a document, anchored on the ``Document`` key index
  ``(organization_id, document_id)``, ordered by type weight x confidence x recency.
- ``relation_path``: shortest path between two documents, at most ``MAX_PATH_HOPS`` hops.
- ``neighbourhood``: documents within one or two hops of seed documents, with the relations
  among the seeds and the documents found.

Permission rule: every ``Document`` a read reaches (the far end of a hop, and every node of
a path) must be in ``allowed_document_ids``; ``None`` means the caller may read every
document of the organization. An empty list reads nothing. The filter is a predicate of the
traversal itself, so an unreadable document is neither returned nor walked through.

Only document-to-document types are traversed, and relation types are interpolated from
the fixed vocabulary only. A failed read is logged with the exception class and raised as
``GraphReadFailed`` (never "no relations"); with the graph off every read is empty.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from functools import cache
from typing import Any
from uuid import UUID

from neo4j import Query  # type: ignore[import-untyped]

from app.core.config import settings as app_settings
from app.core.logging import get_logger
from app.core.metrics_workers import record_graph_query
from app.domains.graph.repositories._base import _get_driver_and_settings
from app.domains.graph.schemas.document_relation_reads import (
    DOCUMENT_TO_DOCUMENT_TYPES,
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
    BASE_RELATION_FIELDS,
    DocumentRelationType,
)

logger = get_logger("graph.repositories.document_relation_queries")

AllowedIds = Sequence[UUID | str] | None
TypeKey = tuple[DocumentRelationType, ...]


class GraphReadFailed(Exception):
    """A graph read failed; the message is generic (no Cypher, host or document data)."""

    def __init__(self, query: str) -> None:
        super().__init__(f"graph read failed: {query}")
        self.query = query


def resolve_types(types: Sequence[DocumentRelationType | str] | None) -> TypeKey:
    """Document-to-document types to traverse, in vocabulary order; all when ``None``.

    Raises ``ValueError`` for a type outside that set (for example ``IN_COLLECTION``).
    """
    if types is None:
        return DOCUMENT_TO_DOCUMENT_TYPES
    wanted: set[DocumentRelationType] = set()
    for value in types:
        try:
            relation_type = DocumentRelationType(str(value).upper())
        except ValueError as exc:
            raise ValueError(f"unknown relation type: {str(value)[:40]}") from exc
        if relation_type not in DOCUMENT_TO_DOCUMENT_TYPES:
            raise ValueError(f"not a document-to-document relation type: {relation_type}")
        wanted.add(relation_type)
    if not wanted:
        raise ValueError("at least one relation type is required")
    return tuple(t for t in DOCUMENT_TO_DOCUMENT_TYPES if t in wanted)


def _pattern(types: TypeKey) -> str:
    return "|".join(t.value for t in types)


@cache
def related_documents_cypher(types: TypeKey) -> str:
    return (
        "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})"
        f"-[r:{_pattern(types)}]-(other:Document {{organization_id: $organization_id}})\n"
        "WHERE r.organization_id = $organization_id\n"
        "  AND other.document_id <> $document_id\n"
        "  AND coalesce(r.confidence, 0.0) >= $min_confidence\n"
        "  AND ($allowed_document_ids IS NULL"
        " OR other.document_id IN $allowed_document_ids)\n"
        "WITH d, r, other, CASE WHEN r.updated_at IS NULL THEN 0\n"
        "     ELSE duration.inDays(datetime(r.updated_at), datetime($now)).days END AS age\n"
        "WITH d, r, other, coalesce($weights[type(r)], 0.0) * coalesce(r.confidence, 0.0)\n"
        "     / (1.0 + toFloat(CASE WHEN age < 0 THEN 0 ELSE age END) / $recency_days)"
        " AS score\n"
        "RETURN other.document_id AS document_id, type(r) AS relation_type,\n"
        "       startNode(r) = d AS outgoing, properties(r) AS properties, score\n"
        "ORDER BY score DESC, document_id, relation_type\n"
        "LIMIT $limit"
    )


@cache
def relation_path_cypher(types: TypeKey, max_hops: int) -> str:
    return (
        "MATCH (a:Document {organization_id: $organization_id,"
        " document_id: $from_document_id}),\n"
        "      (b:Document {organization_id: $organization_id,"
        " document_id: $to_document_id})\n"
        f"MATCH p = shortestPath((a)-[:{_pattern(types)}*1..{max_hops}]-(b))\n"
        "WHERE all(n IN nodes(p) WHERE n.organization_id = $organization_id\n"
        "          AND ($allowed_document_ids IS NULL"
        " OR n.document_id IN $allowed_document_ids))\n"
        "  AND all(r IN relationships(p) WHERE r.organization_id = $organization_id\n"
        "          AND coalesce(r.confidence, 0.0) >= $min_confidence)\n"
        "RETURN [n IN nodes(p) | n.document_id] AS document_ids,\n"
        "       [r IN relationships(p) | {relation_type: type(r),"
        " from_document_id: startNode(r).document_id,\n"
        "        to_document_id: endNode(r).document_id, properties: properties(r)}]"
        " AS relations\n"
        "LIMIT 1"
    )


@cache
def neighbourhood_cypher(types: TypeKey, depth: int) -> str:
    return (
        "MATCH (seed:Document {organization_id: $organization_id})\n"
        "WHERE seed.document_id IN $document_ids\n"
        f"MATCH p = (seed)-[:{_pattern(types)}*1..{depth}]-"
        "(other:Document {organization_id: $organization_id})\n"
        "WHERE NOT other.document_id IN $document_ids\n"
        "  AND all(n IN nodes(p) WHERE n.organization_id = $organization_id\n"
        "          AND ($allowed_document_ids IS NULL"
        " OR n.document_id IN $allowed_document_ids))\n"
        "  AND all(r IN relationships(p) WHERE r.organization_id = $organization_id\n"
        "          AND coalesce(r.confidence, 0.0) >= $min_confidence)\n"
        "WITH other, length(p) AS hops, reduce(s = 1.0, r IN relationships(p) |\n"
        "     s * coalesce($weights[type(r)], 0.0) * coalesce(r.confidence, 0.0)) AS path_score\n"
        "WITH other, min(hops) AS hops, max(path_score) AS score\n"
        "RETURN other.document_id AS document_id, hops, score\n"
        "ORDER BY score DESC, hops, document_id\n"
        "LIMIT $limit"
    )


@cache
def neighbourhood_edges_cypher(types: TypeKey) -> str:
    return (
        "MATCH (a:Document {organization_id: $organization_id})"
        f"-[r:{_pattern(types)}]->(b:Document {{organization_id: $organization_id}})\n"
        "WHERE a.document_id IN $document_ids AND b.document_id IN $document_ids\n"
        "  AND r.organization_id = $organization_id\n"
        "  AND coalesce(r.confidence, 0.0) >= $min_confidence\n"
        "RETURN type(r) AS relation_type, a.document_id AS from_document_id,\n"
        "       b.document_id AS to_document_id, properties(r) AS properties\n"
        "ORDER BY relation_type, from_document_id, to_document_id\n"
        "LIMIT $limit"
    )


def _allowed(allowed_document_ids: AllowedIds) -> list[str] | None:
    if allowed_document_ids is None:
        return None
    return sorted({str(doc_id) for doc_id in allowed_document_ids})


def clamp_limit(limit: int) -> int:
    return max(1, min(int(limit), app_settings.graph_relation_query_max_limit))


def effective_min_confidence(min_confidence: float | None) -> float:
    value = app_settings.graph_relation_min_confidence if min_confidence is None else min_confidence
    return max(0.0, min(1.0, float(value)))


def _weights(types: TypeKey) -> dict[str, float]:
    return {t.value: RELATION_TYPE_WEIGHTS[t] for t in types}


def _edge(record: dict[str, Any]) -> RelationEdge:
    props = dict(record.get("properties") or {})
    return RelationEdge(
        relation_type=DocumentRelationType(record["relation_type"]),
        relation_id=str(props.get("relation_id") or ""),
        from_document_id=str(record["from_document_id"]),
        to_document_id=str(record["to_document_id"]),
        source=props.get("source"),
        confidence=float(props.get("confidence") or 0.0),
    )


def _related(record: dict[str, Any]) -> RelatedDocument:
    props = dict(record.get("properties") or {})
    return RelatedDocument(
        document_id=str(record["document_id"]),
        relation_type=DocumentRelationType(record["relation_type"]),
        relation_id=str(props.get("relation_id") or ""),
        direction="out" if record.get("outgoing") else "in",
        source=props.get("source"),
        confidence=float(props.get("confidence") or 0.0),
        score=round(float(record.get("score") or 0.0), 6),
        updated_at=props.get("updated_at"),
        properties={k: v for k, v in props.items() if k not in BASE_RELATION_FIELDS},
    )


class DocumentRelationQueries:
    """Read-only, permission-filtered traversals of document relations."""

    def is_available(self) -> bool:
        driver, _ = _get_driver_and_settings()
        return driver is not None

    async def related_documents(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        limit: int = 20,
        min_confidence: float | None = None,
    ) -> list[RelatedDocument]:
        type_key = resolve_types(types)
        allowed = _allowed(allowed_document_ids)
        doc = str(document_id)
        if allowed is not None and doc not in allowed:
            return []  # the caller cannot read the document itself
        params = {
            "organization_id": str(organization_id),
            "document_id": doc,
            "allowed_document_ids": allowed,
            "min_confidence": effective_min_confidence(min_confidence),
            "weights": _weights(type_key),
            "recency_days": float(app_settings.graph_relation_recency_days),
            "now": datetime.now(UTC).isoformat(),
            "limit": clamp_limit(limit),
        }
        records = await _run(
            "related_documents",
            str(organization_id),
            [(related_documents_cypher(type_key), params)],
        )
        return [_related(record) for record in records[0]] if records else []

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
    ) -> RelationPath | None:
        """The shortest readable path, or ``None`` when there is none within the hops."""
        type_key = resolve_types(types)
        start, end = str(from_document_id), str(to_document_id)
        if start == end:
            raise ValueError("the two documents must differ")
        allowed = _allowed(allowed_document_ids)
        if allowed is not None and not {start, end} <= set(allowed):
            return None
        hops = max(1, min(int(max_hops), MAX_PATH_HOPS))
        params = {
            "organization_id": str(organization_id),
            "from_document_id": start,
            "to_document_id": end,
            "allowed_document_ids": allowed,
            "min_confidence": effective_min_confidence(min_confidence),
        }
        records = await _run(
            "relation_path",
            str(organization_id),
            [(relation_path_cypher(type_key, hops), params)],
        )
        if not records or not records[0]:
            return None
        row = records[0][0]
        return RelationPath(
            document_ids=[str(doc_id) for doc_id in row.get("document_ids") or []],
            relations=[_edge(rel) for rel in row.get("relations") or []],
        )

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
    ) -> DocumentNeighbourhood:
        """Readable documents within ``depth`` hops of the readable seeds (bounded)."""
        type_key = resolve_types(types)
        allowed = _allowed(allowed_document_ids)
        seeds = sorted({str(doc_id) for doc_id in document_ids})
        if allowed is not None:
            seeds = [seed for seed in seeds if seed in allowed]
        seeds = seeds[:MAX_NEIGHBOURHOOD_SEEDS]
        empty = DocumentNeighbourhood(seed_document_ids=seeds, nodes=[], edges=[])
        if not seeds:
            return empty
        safe_depth = max(1, min(int(depth), MAX_NEIGHBOURHOOD_DEPTH))
        node_limit = clamp_limit(limit)
        org = str(organization_id)
        confidence = effective_min_confidence(min_confidence)
        params = {
            "organization_id": org,
            "document_ids": seeds,
            "allowed_document_ids": allowed,
            "min_confidence": confidence,
            "weights": _weights(type_key),
            "limit": node_limit,
        }
        records = await _run(
            "neighbourhood", org, [(neighbourhood_cypher(type_key, safe_depth), params)]
        )
        nodes = [
            NeighbourhoodNode(
                document_id=str(record["document_id"]),
                hops=int(record.get("hops") or 1),
                score=round(float(record.get("score") or 0.0), 6),
            )
            for record in (records[0] if records else [])
        ]
        if not nodes:
            return empty
        edge_params = {
            "organization_id": org,
            "document_ids": seeds + [node.document_id for node in nodes],
            "min_confidence": confidence,
            "limit": node_limit * 4,
        }
        edge_records = await _run(
            "neighbourhood_edges", org, [(neighbourhood_edges_cypher(type_key), edge_params)]
        )
        edges = [_edge(record) for record in (edge_records[0] if edge_records else [])]
        return DocumentNeighbourhood(seed_document_ids=seeds, nodes=nodes, edges=edges)


async def _run(
    name: str, org: str, queries: list[tuple[str, dict[str, Any]]]
) -> list[list[dict[str, Any]]]:
    """Run read queries in one session; ``[]`` when the graph is off."""
    driver, settings = _get_driver_and_settings()
    if driver is None:
        return []
    timeout = settings.neo4j_query_timeout_seconds

    async def _read(session: Any) -> list[list[dict[str, Any]]]:
        out: list[list[dict[str, Any]]] = []
        for cypher, params in queries:
            result = await session.run(Query(cypher, timeout=timeout), **params)
            out.append([dict(record) for record in await result.data()])
        return out

    started = time.monotonic()
    try:
        async with driver.session(database=settings.neo4j_database) as session:
            records = await asyncio.wait_for(_read(session), timeout=timeout)
        record_graph_query(name, "ok", time.monotonic() - started)
        return records
    except Exception as exc:
        record_graph_query(name, "failed", time.monotonic() - started)
        logger.warning(
            "graph.document_relation_queries.failed",
            query=name,
            organization_id=org,
            error=exc.__class__.__name__,
        )
        raise GraphReadFailed(name) from exc
