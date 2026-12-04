"""Remove a deleted document from the graph, leaving no orphans (R14-04).

One write transaction, every statement bound to the document's organization:

1. delete the document relations touching the ``Document`` node, in both directions
   (``HAS_CHUNK``, ``VERSION_OF``, ``SUPERSEDES``, ``IN_COLLECTION``...), and remember the
   other documents they linked to (their relations are re-synced afterwards, so a
   ``VERSION_OF`` chain closes over the gap) and the ``Collection``, ``Folder`` and
   ``Topic`` nodes they ended at;
2. delete the document's ``Chunk`` nodes with whatever edges are left on them;
3. delete the document's ``ExtractionRun`` nodes;
4. delete the ``Document`` node itself;
5. delete the remembered collection, folder and topic nodes that nothing points to any
   more (no document in them, no child folder), with their own ``CHILD_OF`` edge, then the
   parent folders that became empty that way (one pass per level, at most
   ``MAX_FOLDER_DEPTH`` levels).

Run again, it finds nothing and changes nothing. A failure is logged with the exception
class only and returns ``None``; the caller keeps going (the graph is derived data, and
the R14-01 consistency check reports what is left).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.core.logging import get_logger
from app.domains.graph.repositories._base import _get_driver_and_settings
from app.domains.graph.schema import DOCUMENT_RELATIONSHIP_TYPES

logger = get_logger("graph.repositories.document_deletion")

# Deepest folder chain walked when pruning emptied parent folders.
MAX_FOLDER_DEPTH = 16

FOLDER_ANCESTORS_CYPHER = (
    "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})"
    "-[:IN_FOLDER]->(:Folder)"
    f"-[:CHILD_OF*1..{MAX_FOLDER_DEPTH}]->(p:Folder)\n"
    "WHERE p.organization_id = $organization_id\n"
    "RETURN collect(DISTINCT elementId(p)) AS endpoints"
)

DELETE_DOCUMENT_RELATIONS_CYPHER = (
    "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})"
    "-[r]-(n)\n"
    "WHERE type(r) IN $relation_types\n"
    "WITH r,\n"
    "     CASE WHEN n:Document AND n.organization_id = $organization_id\n"
    "          THEN n.document_id END AS related,\n"
    "     CASE WHEN (n:Collection OR n:Folder OR n:Topic)\n"
    "               AND n.organization_id = $organization_id\n"
    "          THEN elementId(n) END AS endpoint\n"
    "DELETE r\n"
    "RETURN count(r) AS total,\n"
    "       collect(DISTINCT related) AS related_ids,\n"
    "       collect(DISTINCT endpoint) AS endpoints"
)

DELETE_DOCUMENT_CHUNKS_CYPHER = (
    "MATCH (c:Chunk {organization_id: $organization_id, source_document_id: $document_id})\n"
    "DETACH DELETE c\n"
    "RETURN count(c) AS total"
)

DELETE_EXTRACTION_RUNS_CYPHER = (
    "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})"
    "-[:HAS_EXTRACTION_RUN]->(run:ExtractionRun)\n"
    "DETACH DELETE run\n"
    "RETURN count(run) AS total"
)

DELETE_DOCUMENT_NODE_CYPHER = (
    "MATCH (d:Document {organization_id: $organization_id, document_id: $document_id})\n"
    "DETACH DELETE d\n"
    "RETURN count(d) AS total"
)

PRUNE_ENDPOINTS_CYPHER = (
    "UNWIND $endpoints AS endpoint\n"
    "MATCH (n)\n"
    "WHERE elementId(n) = endpoint\n"
    "  AND n.organization_id = $organization_id\n"
    "  AND NOT EXISTS { MATCH (n)<--() }\n"
    "DETACH DELETE n\n"
    "RETURN count(n) AS total"
)


@dataclass(frozen=True)
class DocumentGraphDeletion:
    """What one deletion removed; ``related_document_ids`` are the documents it was linked
    to (same organization), whose relations should be re-synced."""

    document_relations: int = 0
    chunks: int = 0
    extraction_runs: int = 0
    document_node: bool = False
    pruned_nodes: int = 0
    related_document_ids: list[str] = field(default_factory=list)


def _total(records: list[dict[str, Any]]) -> int:
    return int(records[0].get("total") or 0) if records else 0


async def _prune(tx: Any, organization_id: str, endpoints: list[str]) -> int:
    """Delete candidates nothing points to, level by level (a child before its parent)."""
    pruned = 0
    for _level in range(MAX_FOLDER_DEPTH + 1):
        result = await tx.run(
            PRUNE_ENDPOINTS_CYPHER, organization_id=organization_id, endpoints=endpoints
        )
        removed = _total(await result.data())
        if removed == 0:
            break
        pruned += removed
    return pruned


async def _delete(tx: Any, organization_id: str, document_id: str) -> DocumentGraphDeletion:
    keys = {"organization_id": organization_id, "document_id": document_id}
    ancestors = await (await tx.run(FOLDER_ANCESTORS_CYPHER, **keys)).data()
    parents = [str(e) for e in (ancestors[0].get("endpoints") if ancestors else None) or []]
    result = await tx.run(
        DELETE_DOCUMENT_RELATIONS_CYPHER,
        relation_types=list(DOCUMENT_RELATIONSHIP_TYPES),
        **keys,
    )
    records = await result.data()
    first = records[0] if records else {}
    relations = int(first.get("total") or 0)
    related = sorted({str(i) for i in first.get("related_ids") or [] if i is not None})
    endpoints = [str(e) for e in first.get("endpoints") or [] if e is not None]
    endpoints += [p for p in parents if p not in endpoints]
    chunks = _total(await (await tx.run(DELETE_DOCUMENT_CHUNKS_CYPHER, **keys)).data())
    runs = _total(await (await tx.run(DELETE_EXTRACTION_RUNS_CYPHER, **keys)).data())
    node = _total(await (await tx.run(DELETE_DOCUMENT_NODE_CYPHER, **keys)).data())
    pruned = await _prune(tx, organization_id, endpoints) if endpoints else 0
    return DocumentGraphDeletion(
        document_relations=relations,
        chunks=chunks,
        extraction_runs=runs,
        document_node=node > 0,
        pruned_nodes=pruned,
        related_document_ids=[i for i in related if i != document_id],
    )


async def delete_document_graph(
    *, organization_id: UUID | str, document_id: UUID | str
) -> DocumentGraphDeletion | None:
    """Remove the document's node, chunks, runs and relations; ``None`` when it failed.

    With the graph disabled or unreachable nothing is written and an empty result is
    returned.
    """
    driver, settings = _get_driver_and_settings()
    if driver is None:
        return DocumentGraphDeletion()
    org, doc = str(organization_id), str(document_id)

    async def _tx(tx: Any) -> DocumentGraphDeletion:
        return await _delete(tx, org, doc)

    try:
        async with driver.session(database=settings.neo4j_database) as session:
            deletion: DocumentGraphDeletion = await session.execute_write(_tx)
    except Exception as exc:
        logger.warning(
            "graph.document.graph_delete_failed",
            organization_id=org,
            document_id=doc,
            error=exc.__class__.__name__,
        )
        return None
    logger.info(
        "graph.document.graph_deleted",
        organization_id=org,
        document_id=doc,
        document_relations=deletion.document_relations,
        chunks=deletion.chunks,
        extraction_runs=deletion.extraction_runs,
        document_node=deletion.document_node,
        pruned_nodes=deletion.pruned_nodes,
        related_documents=len(deletion.related_document_ids),
    )
    return deletion
