"""Entities two documents share, read from the graph's evidence (R14-06).

``MATCH (chunk)-[:EVIDENCE_FOR]->(entity)<-[:EVIDENCE_FOR]-(chunk)`` joined on the
document each chunk came from, anchored on the organization at every node. Returns document
and entity identifiers only. A failed read returns ``None`` (the caller must not take that
for "no overlap"); an unavailable graph returns ``[]``.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from uuid import UUID

from neo4j import Query  # type: ignore[import-untyped]

from app.core.logging import get_logger
from app.domains.graph.repositories._base import _get_driver_and_settings

logger = get_logger("graph.repositories.document_entity_overlap")

SHARED_ENTITIES_CYPHER = (
    "MATCH (c:Chunk {organization_id: $organization_id, source_document_id: $document_id})"
    "-[:EVIDENCE_FOR]->(e:Entity {organization_id: $organization_id})\n"
    "WITH DISTINCT e\n"
    "MATCH (e)<-[:EVIDENCE_FOR]-(o:Chunk {organization_id: $organization_id})\n"
    "WHERE o.source_document_id IS NOT NULL AND o.source_document_id <> $document_id\n"
    "WITH o.source_document_id AS other, e.entity_id AS entity_id\n"
    "ORDER BY entity_id\n"
    "WITH other, collect(DISTINCT entity_id) AS entity_ids\n"
    "WHERE size(entity_ids) >= $min_entities\n"
    "RETURN other AS document_id, size(entity_ids) AS entity_count,\n"
    "       entity_ids[0..$top_entities] AS top_entity_ids\n"
    "ORDER BY entity_count DESC, document_id\n"
    "LIMIT $limit"
)


@dataclass(frozen=True)
class SharedEntities:
    document_id: str
    entity_count: int
    top_entity_ids: list[str]


class DocumentEntityOverlapRepository:
    async def shared_entities(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        min_entities: int,
        top_entities: int,
        limit: int,
    ) -> list[SharedEntities] | None:
        driver, settings = _get_driver_and_settings()
        if driver is None:
            return []
        org = str(organization_id)
        params = {
            "organization_id": org,
            "document_id": str(document_id),
            "min_entities": min_entities,
            "top_entities": top_entities,
            "limit": limit,
        }
        timeout = settings.neo4j_query_timeout_seconds

        async def _read() -> list[dict[str, object]]:
            async with driver.session(database=settings.neo4j_database) as session:
                result = await session.run(Query(SHARED_ENTITIES_CYPHER, timeout=timeout), **params)
                return list(await result.data())

        try:
            records = await asyncio.wait_for(_read(), timeout=timeout)
        except Exception as exc:
            logger.warning(
                "graph.document_entity_overlap.read_failed",
                organization_id=org,
                error=exc.__class__.__name__,
            )
            return None
        return [
            SharedEntities(
                document_id=str(record["document_id"]),
                entity_count=int(record["entity_count"]),  # type: ignore[call-overload]
                top_entity_ids=[str(i) for i in record["top_entity_ids"]],  # type: ignore[attr-defined]
            )
            for record in records
        ]
