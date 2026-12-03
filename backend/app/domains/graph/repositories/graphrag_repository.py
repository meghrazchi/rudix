"""Neo4j repository for GraphRAG traversal queries (F281).

These are read-only queries used by the chat/RAG pipeline to augment retrieval
with graph context: related entities, multi-hop paths, and evidence links.

All Cypher is parameterized. All queries require organization_id.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from app.core.logging import get_logger
from app.domains.graph.repositories._base import _get_driver_and_settings
from app.domains.graph.schema import RELATIONSHIP_TYPES
from app.domains.graph.services.entity_resolution_service import normalize_entity_name

logger = get_logger("graph.repositories.graphrag")

AllowedDocumentIds = Sequence[UUID | str] | None

# Index hits read before the organization predicate; the index spans every organization.
FULLTEXT_CANDIDATE_LIMIT = 1000
MAX_FULLTEXT_TERMS = 8
_LUCENE_SPECIAL = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
_TERM = re.compile(r"\w+", re.UNICODE)


def _readable_entity(entity: str) -> str:
    """An entity is readable when a chunk of a readable document is evidence for it."""
    return (
        "($allowed_document_ids IS NULL OR EXISTS {"
        " MATCH (rc:Chunk {organization_id: $organization_id})-[:EVIDENCE_FOR]->(" + entity + ")"
        " WHERE rc.source_document_id IN $allowed_document_ids })"
    )


# Aliases carry the document they were found in.
_READABLE_ALIAS = "($allowed_document_ids IS NULL OR a.source_document_id IN $allowed_document_ids)"

_ENTITY_RETURN = (
    "OPTIONAL MATCH (e)-[:HAS_ALIAS]->(a:EntityAlias {organization_id: $organization_id})\n"
    "WITH e, rank, collect(DISTINCT CASE WHEN " + _READABLE_ALIAS + " THEN a.alias_name END)"
    " AS aliases\n"
    "RETURN e.entity_id AS entity_id, e.entity_type AS entity_type,\n"
    "       e.canonical_name AS canonical_name, e.workspace_id AS workspace_id,\n"
    "       e.normalized_name AS normalized_name, aliases\n"
    "ORDER BY rank DESC, e.canonical_name LIMIT $limit"
)

FULLTEXT_ENTITY_LOOKUP_CYPHER = (
    "CALL db.index.fulltext.queryNodes('entity_name_ft', $search, {limit: $candidate_limit})\n"
    "YIELD node, score\n"
    "WHERE node.organization_id = $organization_id\n"
    "OPTIONAL MATCH (owner:Entity {organization_id: $organization_id})-[:HAS_ALIAS]->(node)\n"
    "WITH CASE WHEN node:Entity THEN node ELSE owner END AS e, node, score\n"
    "WHERE e IS NOT NULL\n"
    "  AND (node:Entity OR ($allowed_document_ids IS NULL"
    " OR node.source_document_id IN $allowed_document_ids))\n"
    "WITH e, max(score) AS rank\n"
    "WHERE ($entity_type IS NULL OR e.entity_type = $entity_type)\n"
    "  AND " + _readable_entity("e") + "\n" + _ENTITY_RETURN
)

CONTAINS_ENTITY_LOOKUP_CYPHER = (
    "MATCH (e:Entity {organization_id: $organization_id})\n"
    "OPTIONAL MATCH (e)-[:HAS_ALIAS]->(m:EntityAlias {organization_id: $organization_id})\n"
    "WITH e, m\n"
    "WHERE ($entity_type IS NULL OR e.entity_type = $entity_type)\n"
    "  AND (toLower(e.canonical_name) CONTAINS toLower($name_query)\n"
    "    OR toLower(e.normalized_name) CONTAINS toLower($normalized_query)\n"
    "    OR (m IS NOT NULL AND ($allowed_document_ids IS NULL"
    " OR m.source_document_id IN $allowed_document_ids)\n"
    "        AND (toLower(m.alias_name) CONTAINS toLower($name_query)\n"
    "          OR toLower(m.normalized_name) CONTAINS toLower($normalized_query))))\n"
    "WITH DISTINCT e, 0.0 AS rank\n"
    "WHERE " + _readable_entity("e") + "\n" + _ENTITY_RETURN
)


def _allowed_ids(allowed_document_ids: AllowedDocumentIds) -> list[str] | None:
    if allowed_document_ids is None:
        return None
    return sorted({str(doc_id) for doc_id in allowed_document_ids})


def fulltext_query(name: str) -> str:
    """A Lucene query requiring every term of ``name`` as a prefix; ``""`` when none.

    Terms come from the normalized name (word characters only) and are escaped anyway, so
    user text never reaches Lucene as syntax.
    """
    terms = _TERM.findall(normalize_entity_name(name))[:MAX_FULLTEXT_TERMS]
    escaped = (_LUCENE_SPECIAL.sub(r"\\\1", term) for term in terms)
    return " ".join(f"+{term}*" for term in escaped)


class GraphRAGRepository:
    """Read-only graph traversal queries for the RAG pipeline."""

    async def find_related_entities(
        self,
        *,
        organization_id: UUID | str,
        entity_ids: list[UUID | str],
        depth: int = 2,
        limit: int = 20,
        relationship_types: list[str] | None = None,
        allowed_document_ids: AllowedDocumentIds = None,
    ) -> list[dict]:
        """Return entities reachable within *depth* hops from the seed entity_ids.

        Results are scoped to organization_id and ordered by hop count. With
        ``allowed_document_ids`` (R14-07) a related entity is returned only when at least
        one chunk of a readable document is evidence for it; ``None`` means every document
        of the organization is readable.
        """
        if not entity_ids:
            return []
        allowed = _allowed_ids(allowed_document_ids)
        if allowed == []:
            return []

        driver, settings = _get_driver_and_settings()
        if driver is None:
            return []

        # depth is a Python int from trusted internal callers; max-clamped for safety.
        safe_depth = max(1, min(depth, 5))
        seed_ids = [str(eid) for eid in entity_ids]
        safe_relationship_types = [
            relation_type
            for relation_type in (relationship_types or [])
            if relation_type in RELATIONSHIP_TYPES and relation_type != "EVIDENCE_FOR"
        ]
        relation_filter = ""
        relation_params: dict[str, Any] = {}
        if safe_relationship_types:
            relation_filter = (
                "AND ALL(rel IN relationships(p) WHERE type(rel) IN $relationship_types) "
            )
            relation_params["relationship_types"] = safe_relationship_types

        try:
            async with driver.session(database=settings.neo4j_database) as session:
                result = await asyncio.wait_for(
                    session.run(
                        f"""
                        MATCH (seed:Entity {{organization_id: $organization_id}})
                        WHERE seed.entity_id IN $entity_ids
                        MATCH p = (seed)-[*1..{safe_depth}]-(related:Entity {{organization_id: $organization_id}})
                        WHERE NOT related.entity_id IN $entity_ids
                        {relation_filter}
                        AND {_readable_entity("related")}
                        WITH related, min(length(p)) AS hops
                        RETURN
                            related.entity_id    AS entity_id,
                            related.entity_type  AS entity_type,
                            related.canonical_name AS canonical_name,
                            hops
                        ORDER BY hops, related.canonical_name
                        LIMIT $limit
                        """,
                        organization_id=str(organization_id),
                        entity_ids=seed_ids,
                        limit=limit,
                        allowed_document_ids=allowed,
                        **relation_params,
                    ),
                    timeout=settings.neo4j_query_timeout_seconds,
                )
                records = await result.data()
            return [dict(r) for r in records]
        except Exception as exc:
            logger.warning(
                "graph.graphrag.related_error",
                organization_id=str(organization_id),
                error=exc.__class__.__name__,
            )
            return []

    async def find_entities_by_name(
        self,
        *,
        organization_id: UUID | str,
        name_query: str,
        entity_type: str | None = None,
        limit: int = 10,
        allowed_document_ids: AllowedDocumentIds = None,
    ) -> list[dict]:
        """Entity lookup by name or alias, organization-scoped.

        ``GRAPH_ENTITY_LOOKUP_MODE=fulltext`` (default, R14-07) queries the
        ``entity_name_ft`` index (graph migration 0005) and adds the organization predicate
        after the index lookup. When that query fails (for example the index is missing) or
        finds nothing (the index matches whole-term prefixes, so a mid-word substring such
        as ``corp`` in ``AcmeCorp`` needs the scan), the case-insensitive ``CONTAINS`` scan
        runs instead, in the same session. With
        ``allowed_document_ids`` an entity, and each alias, is returned only when a readable
        document supports it.
        """
        allowed = _allowed_ids(allowed_document_ids)
        if allowed == []:
            return []
        driver, settings = _get_driver_and_settings()
        if driver is None:
            return []

        params: dict[str, Any] = {
            "organization_id": str(organization_id),
            "name_query": name_query,
            "normalized_query": normalize_entity_name(name_query),
            "entity_type": entity_type,
            "allowed_document_ids": allowed,
            "limit": limit,
        }
        search = fulltext_query(name_query)
        use_fulltext = settings.graph_entity_lookup_mode == "fulltext" and bool(search)

        async def _lookup(session: Any) -> list[dict]:
            if use_fulltext:
                try:
                    result = await session.run(
                        FULLTEXT_ENTITY_LOOKUP_CYPHER,
                        search=search,
                        candidate_limit=FULLTEXT_CANDIDATE_LIMIT,
                        **params,
                    )
                    rows = list(await result.data())
                    if rows:
                        return rows
                except Exception as exc:
                    logger.warning(
                        "graph.graphrag.fulltext_fallback",
                        organization_id=str(organization_id),
                        error=exc.__class__.__name__,
                    )
            result = await session.run(CONTAINS_ENTITY_LOOKUP_CYPHER, **params)
            return list(await result.data())

        try:
            async with driver.session(database=settings.neo4j_database) as session:
                records = await asyncio.wait_for(
                    _lookup(session), timeout=settings.neo4j_query_timeout_seconds
                )
            return [dict(r) for r in records]
        except Exception as exc:
            logger.warning(
                "graph.graphrag.name_search_error",
                organization_id=str(organization_id),
                error=exc.__class__.__name__,
            )
            return []

    async def get_evidence_for_entities(
        self,
        *,
        organization_id: UUID | str,
        entity_ids: list[UUID | str],
        limit: int = 50,
        document_ids: AllowedDocumentIds = None,
        confidence_threshold: float | None = None,
    ) -> list[dict]:
        """Return EVIDENCE_FOR links for a set of entities.

        Used by the RAG pipeline to augment answers with source citations from
        the graph without re-running semantic search. ``document_ids=None`` means every
        document of the organization; an empty sequence means no readable document, so
        nothing is returned (R14-07, the same rule as the entity lookups).
        """
        if not entity_ids or (document_ids is not None and not document_ids):
            return []

        driver, settings = _get_driver_and_settings()
        if driver is None:
            return []

        seed_ids = [str(eid) for eid in entity_ids]
        normalized_document_ids = (
            [str(doc_id) for doc_id in document_ids] if document_ids is not None else None
        )

        try:
            async with driver.session(database=settings.neo4j_database) as session:
                result = await asyncio.wait_for(
                    session.run(
                        """
                        MATCH (c:Chunk {organization_id: $organization_id})
                              -[ev:EVIDENCE_FOR]->
                              (e:Entity {organization_id: $organization_id})
                        WHERE e.entity_id IN $entity_ids
                        AND ($confidence_threshold IS NULL OR coalesce(ev.confidence, 0.0) >= $confidence_threshold)
                        AND ($document_ids IS NULL OR c.source_document_id IN $document_ids)
                        RETURN
                            e.entity_id              AS entity_id,
                            e.canonical_name         AS canonical_name,
                            c.chunk_id               AS chunk_id,
                            c.source_document_id     AS source_document_id,
                            c.workspace_id           AS workspace_id,
                            c.source_connector       AS source_connector,
                            ev.document_version_id   AS document_version_id,
                            ev.page_number           AS page_number,
                            ev.external_url          AS external_url,
                            ev.extraction_run_id     AS extraction_run_id,
                            ev.confidence            AS confidence,
                            ev.evidence_text         AS evidence_text,
                            ev.citation_text         AS citation_text,
                            ev.citation_reference    AS citation_reference
                        ORDER BY ev.confidence DESC NULLS LAST
                        LIMIT $limit
                        """,
                        organization_id=str(organization_id),
                        entity_ids=seed_ids,
                        limit=limit,
                        document_ids=normalized_document_ids,
                        confidence_threshold=confidence_threshold,
                    ),
                    timeout=settings.neo4j_query_timeout_seconds,
                )
                records = await result.data()
            return [dict(r) for r in records]
        except Exception as exc:
            logger.warning(
                "graph.graphrag.evidence_error",
                organization_id=str(organization_id),
                error=exc.__class__.__name__,
            )
            return []
