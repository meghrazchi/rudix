"""Permission-safe reads of the document relationship graph (R14-07).

The relations are read from PostgreSQL (``DOCUMENT_RELATIONS_ENABLED``, the default) without a
cache. Only with that off are they read from Neo4j, and then:

``related_documents`` answers from Redis when it can. The key holds the organization (the
cache scope), the document, the relation types, a fingerprint of the caller's readable
documents, the document's graph version, the limit and the confidence floor, so:

- two callers with different permissions never share a value (the fingerprint differs);
- a relation sync that changes the document's relations bumps its graph version
  (``GraphRelationService.sync_document``) and orphans the old value;
- any failure (Redis, cache off, ``GRAPH_RELATION_CACHE_TTL_SECONDS=0``) reads the graph.

A failed graph read raises ``GraphReadFailed`` and is never cached. ``relation_path`` and
``neighbourhood`` are not cached; they pass the same permission filter to the graph.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from typing import Any
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.cache import OrgScope, cache_available, get_or_load
from app.core.config import settings
from app.domains.graph.repositories.document_graph_versions import document_graph_version
from app.domains.graph.repositories.document_relation_queries import (
    AllowedIds,
    DocumentRelationQueries,
    clamp_limit,
    effective_min_confidence,
    resolve_types,
)
from app.domains.graph.repositories.stored_relation_queries import StoredRelationQueries
from app.domains.graph.schemas.document_relation_reads import (
    MAX_PATH_HOPS,
    DocumentNeighbourhood,
    RelatedDocument,
    RelationPath,
)
from app.domains.graph.schemas.document_relations import DocumentRelationType

NAMESPACE_RELATED_DOCUMENTS = "graph_related_documents"
_RELATED_ADAPTER: TypeAdapter[list[RelatedDocument]] = TypeAdapter(list[RelatedDocument])


def permission_fingerprint(allowed_document_ids: AllowedIds) -> str:
    """``org`` for organization-wide access, else a hash of the sorted readable ids."""
    if allowed_document_ids is None:
        return "org"
    joined = ",".join(sorted({str(doc_id) for doc_id in allowed_document_ids}))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:24]


class DocumentRelationReadService:
    def __init__(
        self, queries: DocumentRelationQueries | StoredRelationQueries | None = None
    ) -> None:
        self._given = queries
        self._stored = StoredRelationQueries()
        self._graph = DocumentRelationQueries()

    @property
    def _queries(self) -> DocumentRelationQueries | StoredRelationQueries:
        """PostgreSQL holds every relation between documents; Neo4j answers without it."""
        if self._given is not None:
            return self._given
        return self._stored if settings.document_relations_enabled else self._graph

    def is_available(self) -> bool:
        return self._queries.is_available()

    def _bound(self, session: AsyncSession | None) -> dict[str, Any]:
        """The caller's session for PostgreSQL reads, so a request holds one connection."""
        return {"session": session} if isinstance(self._queries, StoredRelationQueries) else {}

    async def related_documents(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        limit: int = 20,
        session: AsyncSession | None = None,
    ) -> list[RelatedDocument]:
        type_key = resolve_types(types)
        safe_limit = clamp_limit(limit)
        if not self._queries.is_available():
            return []

        queries = self._queries
        if isinstance(queries, StoredRelationQueries):
            # Two indexed lookups: a cache would only add staleness.
            return await queries.related_documents(
                organization_id=organization_id,
                document_id=document_id,
                types=type_key,
                allowed_document_ids=allowed_document_ids,
                limit=safe_limit,
                session=session,
            )

        async def _load() -> list[RelatedDocument]:
            return await queries.related_documents(
                organization_id=organization_id,
                document_id=document_id,
                types=type_key,
                allowed_document_ids=allowed_document_ids,
                limit=safe_limit,
            )

        ttl = settings.graph_relation_cache_ttl_seconds
        if ttl <= 0 or not cache_available():
            return await _load()
        version = await document_graph_version(organization_id, document_id)
        if version is None:
            return await _load()
        key_id = ":".join(
            (
                str(document_id),
                "|".join(t.value for t in type_key),
                permission_fingerprint(allowed_document_ids),
                f"g{version}",
                f"l{safe_limit}",
                f"c{effective_min_confidence(None)}",
            )
        )
        return await get_or_load(
            scope=OrgScope(organization_id),
            namespace=NAMESPACE_RELATED_DOCUMENTS,
            key_id=key_id,
            ttl=ttl,
            adapter=_RELATED_ADAPTER,
            loader=_load,
        )

    async def related_to_many(
        self,
        *,
        organization_id: UUID | str,
        document_ids: Sequence[UUID | str],
        session: AsyncSession | None = None,
    ) -> dict[str, list[RelatedDocument]]:
        """Stored relations of several documents, for a caller that filters them itself.

        The result is not limited to what a person may read: it must be filtered before any
        of it is shown or walked further.
        """
        return await self._stored.related_to_many(
            organization_id=organization_id, document_ids=document_ids, session=session
        )

    async def relation_path(
        self,
        *,
        organization_id: UUID | str,
        from_document_id: UUID | str,
        to_document_id: UUID | str,
        max_hops: int = MAX_PATH_HOPS,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        session: AsyncSession | None = None,
    ) -> RelationPath | None:
        return await self._queries.relation_path(
            **self._bound(session),
            organization_id=organization_id,
            from_document_id=from_document_id,
            to_document_id=to_document_id,
            max_hops=max_hops,
            types=types,
            allowed_document_ids=allowed_document_ids,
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
        session: AsyncSession | None = None,
    ) -> DocumentNeighbourhood:
        return await self._queries.neighbourhood(
            **self._bound(session),
            organization_id=organization_id,
            document_ids=document_ids,
            depth=depth,
            limit=limit,
            types=types,
            allowed_document_ids=allowed_document_ids,
        )
