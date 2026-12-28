from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, Protocol
from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client.http.exceptions import UnexpectedResponse
from qdrant_client.http.models import FieldCondition, MatchAny, MatchValue, PointStruct

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.core.logging import get_logger
from app.core.tracing_context import operation_span
from app.domains.documents.services.embedding_input import embedding_input_hash
from app.domains.documents.services.qdrant_filters import build_organization_filter

logger = get_logger("documents.qdrant")


class ChunkLike(Protocol):
    id: UUID
    document_id: UUID
    page_number: int | None
    chunk_index: int
    text: str
    token_count: int
    qdrant_point_id: str | None
    embedding_model: str
    index_version: str
    chunk_hash: str | None
    section_path: str | None
    language: str | None
    # Hierarchical fields (F211); None for flat chunks.
    chunk_level: int | None
    parent_chunk_id: UUID | None
    child_count: int | None
    # Table-aware chunking (F298).
    chunk_type: str
    table_metadata: dict | None


@dataclass(frozen=True)
class QdrantUpsertResult:
    point_ids_by_chunk_id: dict[UUID, str]
    upserted_count: int
    batch_count: int


@dataclass(frozen=True)
class QdrantDeleteResult:
    deleted: bool


def resolve_write_targets() -> list[str]:
    """Collections a document write goes to, from the last loaded registry snapshot.

    Legacy mode: ``[QDRANT_COLLECTION]``. Alias mode (R06-08): the active generation, plus
    the building one during a build. ``QdrantService.resolve_write_targets()`` is the
    async form that refreshes the registry first.
    """
    from app.domains.vector_index.services.generation_service import registry

    snapshot = registry.cached()
    if snapshot is None:
        return [settings.qdrant_collection]
    return [target.collection_name for target in snapshot.write_targets]


async def _primary_collection() -> str:
    from app.domains.vector_index.services.generation_service import resolve_write_targets

    return (await resolve_write_targets())[0].collection_name


async def _call(method: Callable[..., Any], **kwargs: Any) -> Any:
    """Await an ``AsyncQdrantClient`` call; an injected sync client returns directly."""
    result = method(**kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


class QdrantService:
    """Vector index interactions.

    ``collection_name`` on writes defaults to ``None``, which means the configured
    ``QDRANT_COLLECTION`` (the behaviour before the argument existed). In alias mode
    (R06-08) ``None`` means the active generation's collection for upserts, lookups and
    counts, and every generation whose collection still exists for document deletes.

    R06-07: writes go through ``AsyncQdrantClient`` with ``QDRANT_WRITE_TIMEOUT_SECONDS``
    (an injected sync client, ``qdrant_client.injected_sync_client()``, is used as is).
    The collection is ensured at startup and in the migrate job, not here: an upsert is
    one round trip per batch and a delete one call. A write that finds the configured
    collection missing (404) bootstraps it once and retries.
    """

    def __init__(self, *, batch_size: int = 128) -> None:
        if batch_size < 1:
            raise ValueError("batch_size must be at least 1")
        self.batch_size = batch_size

    @staticmethod
    def build_point_id(
        *,
        document_id: UUID,
        chunk_index: int,
        index_version: str,
    ) -> str:
        normalized_index_version = index_version.strip()
        if not normalized_index_version:
            raise ValueError("index_version is required")
        legacy_key = f"{document_id}:{normalized_index_version}:{chunk_index}"
        # Qdrant point IDs must be unsigned integers or UUID values.
        return str(uuid5(NAMESPACE_URL, legacy_key))

    @staticmethod
    def _client() -> Any:
        injected = qdrant_module.injected_sync_client()
        if injected is not None:
            return injected
        return qdrant_module.get_async_write_client()

    async def _request(self, operation: str, **kwargs: Any) -> Any:
        # R08-10: one span per write-path call (upsert, delete, ...); collection name only.
        with operation_span(
            f"rudix.qdrant.{operation}",
            attributes={"rudix.qdrant.collection": kwargs.get("collection_name")},
        ):
            return await self._request_once(operation, **kwargs)

    async def _request_once(self, operation: str, **kwargs: Any) -> Any:
        method = getattr(self._client(), operation)
        try:
            return await _call(method, **kwargs)
        except UnexpectedResponse as exc:
            if exc.status_code != 404 or kwargs["collection_name"] != settings.qdrant_collection:
                raise
            logger.warning(
                "qdrant.collection.missing_on_write",
                collection=kwargs["collection_name"],
                operation=operation,
            )
            from app.clients.qdrant_bootstrap import bootstrap

            if not await asyncio.to_thread(bootstrap):
                raise
            return await _call(method, **kwargs)

    async def resolve_write_targets(self) -> list[str]:
        """``[active]`` or ``[active, building]`` collections (R06-01 seam, R06-08)."""
        from app.domains.vector_index.services import generation_service

        return [t.collection_name for t in await generation_service.resolve_write_targets()]

    @staticmethod
    async def _target(collection_name: str | None) -> str:
        return collection_name or await _primary_collection()

    @staticmethod
    def _is_valid_qdrant_point_id(point_id: str) -> bool:
        normalized = point_id.strip()
        if not normalized:
            return False
        if normalized.isdigit():
            return True
        try:
            UUID(normalized)
            return True
        except ValueError:
            return False

    async def upsert_chunks(
        self,
        *,
        organization_id: UUID,
        user_id: UUID,
        document_id: UUID,
        filename: str,
        file_type: str,
        chunks: list[ChunkLike],
        vectors_by_chunk_id: dict[UUID, list[float]],
        chunking_strategy: str | None = None,
        chunking_profile_version: str | None = None,
        parent_text_by_chunk_id: dict[UUID, str] | None = None,
        collection_name: str | None = None,
        ingest_run_id: str | None = None,
        embedding_model: str | None = None,
        vector_size: int | None = None,
    ) -> QdrantUpsertResult:
        """Upsert the chunks' points.

        ``embedding_model`` overrides the payload's model (a generation filled with another
        model than the chunk rows name, R06-08); ``vector_size`` is the target collection's
        dimension (default ``QDRANT_VECTOR_SIZE``).
        """
        if not chunks:
            return QdrantUpsertResult(point_ids_by_chunk_id={}, upserted_count=0, batch_count=0)

        expected_size = vector_size or settings.qdrant_vector_size
        point_ids_by_chunk_id: dict[UUID, str] = {}
        points: list[PointStruct] = []
        for chunk in chunks:
            vector = vectors_by_chunk_id.get(chunk.id)
            if vector is None:
                raise ValueError(f"missing embedding vector for chunk {chunk.id}")
            if len(vector) != expected_size:
                raise ValueError(
                    f"embedding dimension mismatch for chunk {chunk.id}: "
                    f"expected {expected_size}, got {len(vector)}"
                )

            point_id = chunk.qdrant_point_id
            if point_id is None or not self._is_valid_qdrant_point_id(point_id):
                point_id = self.build_point_id(
                    document_id=document_id,
                    chunk_index=chunk.chunk_index,
                    index_version=chunk.index_version,
                )
            point_ids_by_chunk_id[chunk.id] = point_id
            payload: dict[str, Any] = {
                "organization_id": str(organization_id),
                "user_id": str(user_id),
                "document_id": str(document_id),
                "chunk_id": str(chunk.id),
                "filename": filename,
                "file_type": file_type,
                "page_number": chunk.page_number,
                "chunk_index": chunk.chunk_index,
                "text": chunk.text,
                "token_count": chunk.token_count,
                "embedding_model": embedding_model or chunk.embedding_model,
                "index_version": chunk.index_version,
                # The embedded text's hash (context header included), for vector reuse.
                "chunk_hash": embedding_input_hash(chunk, filename=filename),
                "section_path": chunk.section_path,
                "language": chunk.language,
                "chunking_strategy": chunking_strategy,
                "chunking_profile_version": chunking_profile_version,
                "chunk_level": chunk.chunk_level,
                "parent_chunk_id": (str(chunk.parent_chunk_id) if chunk.parent_chunk_id else None),
                "child_count": chunk.child_count,
                "chunk_type": getattr(chunk, "chunk_type", "text"),
            }
            if settings.qdrant_store_parent_text:
                payload["parent_text"] = (parent_text_by_chunk_id or {}).get(chunk.id)
            if ingest_run_id is not None:
                # R06-06: the run that wrote the point; the index stage deletes the rest.
                payload["ingest_run_id"] = ingest_run_id
            points.append(PointStruct(id=point_id, vector=vector, payload=payload))

        target = await self._target(collection_name)
        batch_count = 0
        for start in range(0, len(points), self.batch_size):
            await self._request(
                "upsert",
                collection_name=target,
                points=points[start : start + self.batch_size],
                wait=True,
            )
            batch_count += 1

        return QdrantUpsertResult(
            point_ids_by_chunk_id=point_ids_by_chunk_id,
            upserted_count=len(points),
            batch_count=batch_count,
        )

    async def delete_document_points(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        index_version: str | None = None,
        collection_name: str | None = None,
    ) -> QdrantDeleteResult:
        filter_selector = build_organization_filter(
            organization_id=str(organization_id),
            document_ids=[str(document_id)],
            index_version=index_version,
        )
        from app.domains.vector_index.services import org_index_service
        from app.domains.vector_index.services.generation_service import (
            configured_alias,
            resolve_delete_collections,
        )

        org_collections: list[str] = []
        if collection_name is not None:
            targets = [collection_name]
        else:
            # R11-08: the organization's own generations hold its points too.
            org_collections = await org_index_service.delete_collections(organization_id)
            targets = list(dict.fromkeys([*await resolve_delete_collections(), *org_collections]))
        # Alias mode only; legacy mode keeps raising on a missing collection, as before.
        tolerate_missing = collection_name is None and configured_alias() is not None
        for target in targets:
            if target in org_collections:
                await self.delete_organization_points(
                    collection_name=target, points_selector=filter_selector
                )
                continue
            try:
                await self._request(
                    "delete",
                    collection_name=target,
                    points_selector=filter_selector,
                    wait=True,
                )
            except UnexpectedResponse as exc:
                # R06-08: a generation whose collection is already gone (drop-retired
                # stopped between the collection delete and the state update, or an
                # operator removed it) holds no points; it must not block deletion.
                if not tolerate_missing or exc.status_code != 404:
                    raise
                logger.warning("qdrant.collection.missing_on_delete", collection=target)
        return QdrantDeleteResult(deleted=True)

    async def delete_organization_points(
        self,
        *,
        collection_name: str,
        organization_id: UUID | None = None,
        points_selector: Any = None,
    ) -> bool:
        """Delete the organization's points (or ``points_selector``) in one collection of an
        organization generation (R11-08); False when the collection does not exist."""
        if points_selector is None:
            if organization_id is None:
                raise ValueError("organization_id is required")
            points_selector = build_organization_filter(organization_id=str(organization_id))
        try:
            await self._request(
                "delete",
                collection_name=collection_name,
                points_selector=points_selector,
                wait=True,
            )
        except UnexpectedResponse as exc:
            if exc.status_code != 404:
                raise
            logger.warning("qdrant.collection.missing_on_delete", collection=collection_name)
            return False
        return True

    async def find_reusable_vectors(
        self,
        *,
        organization_id: UUID,
        embedding_model: str,
        chunk_hashes: Iterable[str | None],
        collection_name: str | None = None,
        vector_size: int | None = None,
    ) -> dict[str, list[float]]:
        """Stored vectors by chunk hash for this organisation and embedding model (R06-06).

        One scroll per call in the usual case. The filter always carries
        ``organization_id``, so a vector is never reused across organisations; a hit whose
        dimension differs from ``QDRANT_VECTOR_SIZE`` is ignored (the chunk is embedded
        again). The scroll limit is the number of hashes, so copies of one text in other
        documents of the organisation can fill the page; when a page comes back full and
        hashes are still missing, a further scroll asks for only the missing hashes, up to
        ``EMBEDDING_REUSE_MAX_LOOKUPS`` scrolls in all.
        """
        missing = sorted({value for value in chunk_hashes if value})
        if not missing or not embedding_model.strip():
            return {}
        expected_size = vector_size or settings.qdrant_vector_size
        target = await self._target(collection_name)
        found: dict[str, list[float]] = {}
        for _ in range(settings.embedding_reuse_max_lookups):
            points = await self._scroll_reusable(
                organization_id=organization_id,
                embedding_model=embedding_model,
                chunk_hashes=missing,
                collection_name=target,
            )
            before = len(found)
            for point in points:
                payload = getattr(point, "payload", None) or {}
                chunk_hash = payload.get("chunk_hash")
                vector = getattr(point, "vector", None)
                if (
                    chunk_hash in missing
                    and payload.get("organization_id") == str(organization_id)
                    and isinstance(vector, list)
                    and len(vector) == expected_size
                ):
                    found.setdefault(str(chunk_hash), [float(value) for value in vector])
            page_full = len(points) >= len(missing)
            missing = [value for value in missing if value not in found]
            if not missing or not page_full or len(found) == before:
                break
        return found

    async def _scroll_reusable(
        self,
        *,
        organization_id: UUID,
        embedding_model: str,
        chunk_hashes: list[str],
        collection_name: str,
    ) -> list[Any]:
        query_filter = build_organization_filter(organization_id=str(organization_id))
        query_filter.must = [
            *(query_filter.must or []),  # type: ignore[misc]
            FieldCondition(key="embedding_model", match=MatchValue(value=embedding_model)),
            FieldCondition(key="chunk_hash", match=MatchAny(any=chunk_hashes)),
        ]
        points, _ = await self._request(
            "scroll",
            collection_name=collection_name,
            scroll_filter=query_filter,
            limit=len(chunk_hashes),
            with_payload=["chunk_hash", "organization_id"],
            with_vectors=True,
        )
        return list(points)

    async def delete_stale_document_points(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        index_version: str,
        ingest_run_id: str,
        collection_name: str | None = None,
    ) -> None:
        """Delete the document's points of this index version not written by this run."""
        query_filter = build_organization_filter(
            organization_id=str(organization_id),
            document_ids=[str(document_id)],
            index_version=index_version,
        )
        query_filter.must_not = [
            FieldCondition(key="ingest_run_id", match=MatchValue(value=ingest_run_id))
        ]
        await self._request(
            "delete",
            collection_name=await self._target(collection_name),
            points_selector=query_filter,
            wait=True,
        )

    async def count_document_points(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        index_version: str,
        collection_name: str | None = None,
    ) -> int:
        result = await self._request(
            "count",
            collection_name=await self._target(collection_name),
            count_filter=build_organization_filter(
                organization_id=str(organization_id),
                document_ids=[str(document_id)],
                index_version=index_version,
            ),
            exact=True,
        )
        return int(getattr(result, "count", 0))
