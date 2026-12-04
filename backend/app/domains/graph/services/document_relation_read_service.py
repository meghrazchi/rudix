"""Cached, permission-safe reads of the document relationship graph (R14-07).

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
from uuid import UUID

from pydantic import TypeAdapter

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
    def __init__(self, queries: DocumentRelationQueries | None = None) -> None:
        self._queries = queries or DocumentRelationQueries()

    def is_available(self) -> bool:
        return self._queries.is_available()

    async def related_documents(
        self,
        *,
        organization_id: UUID | str,
        document_id: UUID | str,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
        limit: int = 20,
    ) -> list[RelatedDocument]:
        type_key = resolve_types(types)
        safe_limit = clamp_limit(limit)
        if not self._queries.is_available():
            return []

        async def _load() -> list[RelatedDocument]:
            return await self._queries.related_documents(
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

    async def relation_path(
        self,
        *,
        organization_id: UUID | str,
        from_document_id: UUID | str,
        to_document_id: UUID | str,
        max_hops: int = MAX_PATH_HOPS,
        types: Sequence[DocumentRelationType | str] | None = None,
        allowed_document_ids: AllowedIds = None,
    ) -> RelationPath | None:
        return await self._queries.relation_path(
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
    ) -> DocumentNeighbourhood:
        return await self._queries.neighbourhood(
            organization_id=organization_id,
            document_ids=document_ids,
            depth=depth,
            limit=limit,
            types=types,
            allowed_document_ids=allowed_document_ids,
        )
