"""Organization-scoped graph export (R17-05).

Nodes and relationships of the Neo4j graph that belong to the organization, with all their
properties, including the document relation edges (R14-02). Neo4j is optional: with
``ENTERPRISE_GRAPH_ENABLED`` off, or no driver, the step is skipped with a note in
``report.json``. Node and relationship rows carry the Neo4j element id as ``id`` so the
importer can wire edges (``start`` and ``end`` are node ids) without relying on property
keys. Both queries are keyset paginated on the element id and parameterized.

``graph/nodes.ndjson`` rows: ``{id, labels, properties}``;
``graph/relationships.ndjson`` rows: ``{id, type, start, end, properties}``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any, Final
from uuid import UUID

from app.core.config import settings
from app.core.logging import get_logger
from app.domains.portability.archive import ArchiveWriter
from app.domains.portability.services.export.bridge import LoopBridge
from app.domains.portability.services.export.findings import Findings
from app.domains.portability.services.export.progress import ExportCancelled, ProgressTracker

PAGE_SIZE: Final[int] = 500
NODES_QUERY: Final[str] = (
    "MATCH (n) WHERE n.organization_id = $org AND elementId(n) > $last "
    "RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS properties "
    "ORDER BY elementId(n) LIMIT $limit"
)
RELATIONSHIPS_QUERY: Final[str] = (
    "MATCH (a)-[r]->(b) WHERE a.organization_id = $org AND b.organization_id = $org "
    "AND elementId(r) > $last "
    "RETURN elementId(r) AS id, type(r) AS type, elementId(a) AS start_id, "
    "elementId(b) AS end_id, properties(r) AS properties "
    "ORDER BY elementId(r) LIMIT $limit"
)
_logger = get_logger("portability.export")


def graph_driver() -> Any | None:
    """The shared driver when the enterprise graph is enabled and connected."""
    if not settings.enterprise_graph_enabled:
        return None
    from app.clients.neo4j_client import get_driver

    return get_driver()


def graph_value(value: Any) -> Any:
    """JSON-native form of a Neo4j property (temporal and spatial types become text)."""
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, list | tuple):
        return [graph_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): graph_value(v) for k, v in value.items()}
    iso = getattr(value, "iso_format", None)
    return iso() if callable(iso) else str(value)


async def _pages(
    driver: Any, query: str, organization_id: UUID, tracker: ProgressTracker, shape: Any
) -> AsyncIterator[dict[str, Any]]:
    last = ""
    while True:
        async with driver.session(database=settings.neo4j_database) as session:
            result = await session.run(
                query, {"org": str(organization_id), "last": last, "limit": PAGE_SIZE}
            )
            records = await result.data()
        for record in records:
            yield shape(record)
        await tracker.batch(rows=len(records))
        if len(records) < PAGE_SIZE:
            return
        last = records[-1]["id"]


def _node(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "labels": sorted(record["labels"]),
        "properties": graph_value(record["properties"]),
    }


def _relationship(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": record["id"],
        "type": record["type"],
        "start": record["start_id"],
        "end": record["end_id"],
        "properties": graph_value(record["properties"]),
    }


def write_graph(
    writer: ArchiveWriter,
    bridge: LoopBridge,
    driver: Any | None,
    organization_id: UUID,
    tracker: ProgressTracker,
    findings: Findings,
) -> tuple[int, int]:
    """Runs in the writer thread; returns ``(nodes, relationships)`` written."""
    if driver is None:
        findings.note("graph export skipped: the enterprise graph is not enabled or connected")
        return 0, 0
    try:
        nodes = writer.add_graph_nodes(
            bridge.iterate(_pages(driver, NODES_QUERY, organization_id, tracker, _node))
        )
        edges = writer.add_graph_relationships(
            bridge.iterate(
                _pages(driver, RELATIONSHIPS_QUERY, organization_id, tracker, _relationship)
            )
        )
    except Exception as exc:
        if isinstance(exc, ExportCancelled):
            raise
        _logger.warning("portability.export.graph_failed", error_type=type(exc).__name__)
        findings.problem("the graph could not be read; the graph was not exported")
        return 0, 0
    return nodes, edges
