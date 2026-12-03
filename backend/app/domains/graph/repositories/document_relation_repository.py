"""Batched writes and the sync read for document relations (R14-02).

Writes go through ``run_write_batches``: one ``UNWIND $rows`` statement per relation type,
one write transaction per ``GRAPH_WRITE_BATCH_SIZE`` rows, a single ``$organization_id``
bound on every node and relationship, MERGE on the node keys and on ``relation_id``
(Neo4j Community has no node-key constraints, D9). Labels and relationship types are
interpolated only from the fixed vocabulary in ``schemas.document_relations``.

The read returns the relations of the given types that touch one document, so the service
can diff them against Postgres. Like the other graph repositories, a failure is logged
with the exception class only and never raised: writes return the batches committed, the
read returns ``None``.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import cache
from typing import Any
from uuid import UUID

from neo4j import Query  # type: ignore[import-untyped]

from app.core.logging import get_logger
from app.domains.graph.repositories._base import _get_driver_and_settings
from app.domains.graph.repositories.batch_writes import run_write_batches
from app.domains.graph.schema import NODE_KEYS
from app.domains.graph.schemas.document_relations import (
    BASE_RELATION_FIELDS,
    RELATION_ENDPOINTS,
    DocumentRelationType,
)

logger = get_logger("graph.repositories.document_relation")

UPSERT_KIND = "document_relation"
DELETE_KIND = "document_relation_delete"


@cache
def upsert_relations_cypher(relation_type: DocumentRelationType) -> str:
    from_label, to_label = RELATION_ENDPOINTS[relation_type]
    from_key, to_key = NODE_KEYS[from_label], NODE_KEYS[to_label]
    # A Chunk created here records its document, like the evidence write does.
    chunk_owner = ", b.source_document_id = row.from_id" if to_label == "Chunk" else ""
    return (
        "UNWIND $rows AS row\n"
        f"MERGE (a:{from_label} {{organization_id: $organization_id, {from_key}: row.from_id}})\n"
        "ON CREATE SET a.created_at = $now\n"
        f"MERGE (b:{to_label} {{organization_id: $organization_id, {to_key}: row.to_id}})\n"
        f"ON CREATE SET b.created_at = $now{chunk_owner}\n"
        f"MERGE (a)-[r:{relation_type.value} {{relation_id: row.relation_id}}]->(b)\n"
        "ON CREATE SET r.created_at = $now\n"
        "SET r.organization_id = $organization_id,\n"
        "    r.source = row.source,\n"
        "    r.confidence = row.confidence,\n"
        "    r.updated_at = $now\n"
        "SET r += row.properties"
    )


@cache
def delete_relations_cypher(relation_type: DocumentRelationType) -> str:
    return (
        "UNWIND $rows AS row\n"
        f"MATCH ()-[r:{relation_type.value} {{relation_id: row.relation_id}}]->()\n"
        "WHERE r.organization_id = $organization_id\n"
        "DELETE r"
    )


@cache
def relations_by_id_cypher(relation_type: DocumentRelationType) -> str:
    return (
        "UNWIND $relation_ids AS relation_id\n"
        f"MATCH ()-[r:{relation_type.value} {{relation_id: relation_id}}]->()\n"
        "WHERE r.organization_id = $organization_id\n"
        "RETURN type(r) AS relation_type, properties(r) AS properties"
    )


DOCUMENT_RELATIONS_CYPHER = (
    "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})"
    "-[r]-(o)\n"
    "WHERE type(r) IN $types\n"
    "  AND r.organization_id = $organization_id\n"
    "  AND r.relation_id IS NOT NULL\n"
    "RETURN DISTINCT type(r) AS relation_type, properties(r) AS properties,\n"
    "       o.document_id AS other_document_id, startNode(r) = d AS starts_here"
)


@dataclass(frozen=True)
class StoredRelation:
    """A relation as the graph holds it; ``properties`` excludes the base fields."""

    relation_type: DocumentRelationType
    relation_id: str
    source: str | None
    confidence: float | None
    properties: dict[str, Any] = field(default_factory=dict)
    # The other endpoint when it is a Document (R14-07: its graph version is bumped too).
    other_document_id: str | None = None
    # True when the document is the start node; ``None`` for reads by id (R14-05).
    starts_here: bool | None = None


def _stored(record: dict[str, Any]) -> StoredRelation:
    props = dict(record.get("properties") or {})
    confidence = props.get("confidence")
    return StoredRelation(
        relation_type=DocumentRelationType(record["relation_type"]),
        relation_id=str(props["relation_id"]),
        source=props.get("source"),
        confidence=float(confidence) if confidence is not None else None,
        properties={k: v for k, v in props.items() if k not in BASE_RELATION_FIELDS},
        other_document_id=(
            str(record["other_document_id"]) if record.get("other_document_id") else None
        ),
        starts_here=record.get("starts_here"),
    )


class DocumentRelationRepository:
    """Upserts, deletes and the per-document read for document relations."""

    def is_available(self) -> bool:
        driver, _ = _get_driver_and_settings()
        return driver is not None

    async def upsert_relations(
        self,
        *,
        organization_id: UUID | str,
        relation_type: DocumentRelationType,
        rows: Sequence[dict[str, Any]],
    ) -> int:
        """MERGE the endpoints and the relations of one type; returns batches committed."""
        return await _write(
            UPSERT_KIND, upsert_relations_cypher(relation_type), organization_id, rows
        )

    async def delete_relations(
        self,
        *,
        organization_id: UUID | str,
        relation_type: DocumentRelationType,
        relation_ids: Sequence[str],
    ) -> int:
        """Delete relations of one type by id, within the organization only."""
        rows = [{"relation_id": relation_id} for relation_id in relation_ids]
        return await _write(
            DELETE_KIND, delete_relations_cypher(relation_type), organization_id, rows
        )

    async def list_document_relations(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        relation_types: Sequence[DocumentRelationType],
    ) -> list[StoredRelation] | None:
        """Relations of ``relation_types`` with the document as either endpoint.

        Returns ``[]`` when the graph is unavailable or no type is asked for, and ``None``
        when the read failed (the caller must not treat that as "no relations").
        """
        driver, settings = _get_driver_and_settings()
        if driver is None or not relation_types:
            return []
        org = str(organization_id)
        params = {
            "organization_id": org,
            "document_id": str(document_id),
            "types": sorted({t.value for t in relation_types}),
        }
        return await _read_all(driver, settings, org, [(DOCUMENT_RELATIONS_CYPHER, params)])

    async def get_relations(
        self,
        *,
        organization_id: UUID | str,
        relation_ids: dict[DocumentRelationType, Sequence[str]],
    ) -> list[StoredRelation] | None:
        """Relations by id, per type, within the organization (``None`` when the read failed).

        Used for relations that do not touch the synced document (``CHILD_OF``), which the
        per-document read cannot reach.
        """
        driver, settings = _get_driver_and_settings()
        wanted = {t: list(ids) for t, ids in relation_ids.items() if ids}
        if driver is None or not wanted:
            return []
        org = str(organization_id)
        queries = [
            (relations_by_id_cypher(t), {"organization_id": org, "relation_ids": ids})
            for t, ids in sorted(wanted.items())
        ]
        return await _read_all(driver, settings, org, queries)


async def _read_all(
    driver: Any, settings: Any, org: str, queries: list[tuple[str, dict[str, Any]]]
) -> list[StoredRelation] | None:
    timeout = settings.neo4j_query_timeout_seconds

    async def _read(session: Any) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        for cypher, params in queries:
            result = await session.run(Query(cypher, timeout=timeout), **params)
            records.extend(await result.data())
        return records

    try:
        async with driver.session(database=settings.neo4j_database) as session:
            records = await asyncio.wait_for(_read(session), timeout=timeout)
        return [_stored(record) for record in records]
    except Exception as exc:
        logger.warning(
            "graph.document_relation.read_failed",
            organization_id=org,
            error=exc.__class__.__name__,
        )
        return None


async def _write(
    kind: str, cypher: str, organization_id: UUID | str, rows: Sequence[dict[str, Any]]
) -> int:
    org = str(organization_id)
    now = datetime.now(UTC).isoformat()

    async def _work(tx: Any, batch: list[dict[str, Any]]) -> None:
        await tx.run(cypher, rows=batch, organization_id=org, now=now)

    return await run_write_batches(kind=kind, organization_id=org, rows=rows, work=_work)
