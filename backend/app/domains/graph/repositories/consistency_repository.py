"""Graph consistency check: duplicate keys, orphans, cross-organization edges (R14-01).

Uniqueness on Neo4j Community is enforced by MERGE on the node key (D9); this check reports
what slipped through. It runs from ``scripts/check_graph_consistency.py`` (every
organization, or one) and from ``GET /admin/graph/health?include_consistency=true`` (the
caller's organization). Read-only, counts only. Each count carries the Neo4j query timeout
as a server-side transaction timeout (so the server stops the query too) and the client
waits at most that long for the run and the streamed result together. The queries run one
after another (one per keyed label, three orphan counts, one cross-organization count), so
the worst case is that many times the query timeout. The organization-scoped
cross-organization count is anchored on keyed labels; see ``cross_organization_cypher``.
A failure returns ``checked=false`` with a safe reason, never the driver's message.
"""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from neo4j import Query  # type: ignore[import-untyped]

from app.core.logging import get_logger
from app.domains.graph.repositories._base import _get_driver_and_settings
from app.domains.graph.schema import NODE_KEYS
from app.domains.graph.schemas.consistency import GraphConsistencyReport

logger = get_logger("graph.repositories.consistency")


def _node(var: str, label: str, scoped: bool) -> str:
    # Labels come from the fixed NODE_KEYS vocabulary, never from input.
    if scoped:
        return f"({var}:{label} {{organization_id: $organization_id}})"
    return f"({var}:{label})"


def duplicate_key_cypher(label: str, key: str, *, scoped: bool) -> str:
    return (
        f"MATCH {_node('n', label, scoped)}\n"
        f"WHERE n.{key} IS NOT NULL\n"
        f"WITH n.organization_id AS org, n.{key} AS key, count(*) AS copies\n"
        "WHERE copies > 1\n"
        "RETURN count(*) AS total"
    )


def orphan_cyphers(*, scoped: bool) -> dict[str, str]:
    return {
        "chunks_without_document": (
            f"MATCH {_node('c', 'Chunk', scoped)}\n"
            "WHERE c.source_document_id IS NOT NULL\n"
            "  AND NOT EXISTS { MATCH (d:Document {organization_id: c.organization_id,\n"
            "                                      document_id: c.source_document_id}) }\n"
            "RETURN count(c) AS total"
        ),
        "aliases_without_entity": (
            f"MATCH {_node('a', 'EntityAlias', scoped)}\n"
            "WHERE NOT EXISTS { MATCH (:Entity)-[:HAS_ALIAS]->(a) }\n"
            "RETURN count(a) AS total"
        ),
        "chunks_without_edges": (
            f"MATCH {_node('c', 'Chunk', scoped)}\n"
            "WHERE NOT EXISTS { MATCH (c)--() }\n"
            "RETURN count(c) AS total"
        ),
    }


_CROSS_ORGANIZATION_WHERE = (
    "WHERE a.organization_id <> b.organization_id\n"
    "   OR (r.organization_id IS NOT NULL AND r.organization_id <> a.organization_id)\n"
)


def cross_organization_cypher(*, scoped: bool) -> str:
    if not scoped:
        # Whole-deployment check (script only): every relationship of every tenant.
        return f"MATCH (a)-[r]->(b)\n{_CROSS_ORGANIZATION_WHERE}RETURN count(r) AS total"
    # Scoped: anchor on the caller's keyed-label nodes so the cost
    # follows the organization's size, not the shared graph's. UNION removes repeats.
    # Not covered by this form: edges between two unkeyed nodes (ExtractionRun, Community...)
    # and a relationship stamped with the caller's organization_id whose endpoints both
    # belong to another organization. The whole-deployment form above counts both.
    branches = "\n  UNION\n".join(
        f"  MATCH {_node('a', label, scoped=True)}-[r]-(b)\n"
        + "".join(f"  {line}\n" for line in _CROSS_ORGANIZATION_WHERE.splitlines())
        + "  RETURN r"
        for label in NODE_KEYS
    )
    return f"CALL {{\n{branches}\n}}\nRETURN count(DISTINCT r) AS total"


async def _run_count(session: Any, cypher: str, organization_id: str | None, timeout: float) -> int:
    result = await session.run(Query(cypher, timeout=timeout), organization_id=organization_id)
    records = await result.data()
    if not records:
        return 0
    return int(records[0].get("total") or 0)


async def _count(session: Any, cypher: str, organization_id: str | None, timeout: float) -> int:
    return await asyncio.wait_for(
        _run_count(session, cypher, organization_id, timeout), timeout=timeout
    )


async def check_graph_consistency(
    organization_id: UUID | str | None = None,
) -> GraphConsistencyReport:
    """Count duplicate keys, orphans and cross-organization edges (one org, or all)."""
    org = str(organization_id) if organization_id is not None else None
    driver, settings = _get_driver_and_settings()
    if driver is None:
        return GraphConsistencyReport(
            organization_id=org, checked=False, detail="graph_unavailable"
        )
    scoped = org is not None
    timeout = settings.neo4j_query_timeout_seconds
    try:
        async with driver.session(database=settings.neo4j_database) as session:
            duplicates = {
                label: await _count(
                    session, duplicate_key_cypher(label, key, scoped=scoped), org, timeout
                )
                for label, key in NODE_KEYS.items()
            }
            orphans = {
                kind: await _count(session, cypher, org, timeout)
                for kind, cypher in orphan_cyphers(scoped=scoped).items()
            }
            cross = await _count(session, cross_organization_cypher(scoped=scoped), org, timeout)
    except Exception as exc:
        logger.warning(
            "graph.consistency.failed",
            organization_id=org,
            error=exc.__class__.__name__,
        )
        return GraphConsistencyReport(
            organization_id=org, checked=False, detail="consistency_query_failed"
        )
    report = GraphConsistencyReport(
        organization_id=org,
        checked=True,
        duplicate_keys=duplicates,
        orphans=orphans,
        cross_organization_edges=cross,
    )
    logger.info(
        "graph.consistency.checked",
        organization_id=org,
        consistent=report.consistent,
        duplicate_keys=sum(duplicates.values()),
        orphans=sum(orphans.values()),
        cross_organization_edges=cross,
    )
    return report
