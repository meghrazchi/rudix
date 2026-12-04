"""Document vectors in Qdrant for similarity relations (R14-06).

One point per document: the mean of its chunk vectors (read from the active chunk
collection, current index version), L2-normalised. Points live in the collection
``GRAPH_DOCUMENT_VECTORS_COLLECTION`` (suffixed with the vector size when it differs from
``QDRANT_VECTOR_SIZE``, so a model change never meets a collection of another size). The
point id is a UUID5 of organization and document, so a rewrite replaces the point. The
payload holds ``organization_id``, ``document_id``, ``index_generation`` (the active chunk
generation, 0 in legacy mode) and a hash of the vector; never text.

Every read and delete carries the organization filter, and a hit whose payload names
another organization is dropped. Clients come from ``app.clients.qdrant_client`` (an
injected sync client is used as is, like ``QdrantService``). Errors propagate: the builder
treats them as a failed builder, which keeps the existing edges.
"""

from __future__ import annotations

import hashlib
import inspect
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import NAMESPACE_URL, UUID, uuid5

from qdrant_client.http.exceptions import UnexpectedResponse
from qdrant_client.http.models import (
    FieldCondition,
    Filter,
    FilterSelector,
    IntegerIndexParams,
    IntegerIndexType,
    KeywordIndexParams,
    KeywordIndexType,
    MatchValue,
    PointStruct,
    QueryRequest,
    VectorParams,
)

from app.clients import qdrant_client as qdrant_module
from app.clients.factory import qdrant_distance_to_model
from app.core.config import settings
from app.core.logging import get_logger
from app.domains.documents.services.qdrant_filters import build_organization_filter

logger = get_logger("graph.repositories.document_vector")

_SCROLL_PAGE = 256
_ensured: set[str] = set()


@dataclass(frozen=True)
class MeanVector:
    values: list[float]
    vector_hash: str
    chunk_count: int
    generation: int


@dataclass(frozen=True)
class StoredVector:
    vector_hash: str | None
    generation: int | None


@dataclass(frozen=True)
class Neighbour:
    document_id: UUID
    score: float


def point_id(organization_id: UUID | str, document_id: UUID | str) -> str:
    return str(uuid5(NAMESPACE_URL, f"rudix-document-vector:{organization_id}:{document_id}"))


def mean_of(vectors: Sequence[Sequence[float]], size: int) -> list[float] | None:
    """Normalised mean of the vectors of length ``size``; ``None`` when none qualifies."""
    total = [0.0] * size
    used = 0
    for vector in vectors:
        if len(vector) != size:
            continue
        used += 1
        for index, value in enumerate(vector):
            total[index] += float(value)
    if not used:
        return None
    norm = math.sqrt(sum(value * value for value in total))
    if norm == 0.0 or not math.isfinite(norm):
        return None
    return [value / norm for value in total]


def hash_vector(values: Sequence[float]) -> str:
    text = ",".join(f"{value:.6f}" for value in values)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:32]


async def _call(method: Callable[..., Any], **kwargs: Any) -> Any:
    result = method(**kwargs)
    if inspect.isawaitable(result):
        return await result
    return result


def _is_missing(exc: UnexpectedResponse) -> bool:
    return exc.status_code == 404


class DocumentVectorRepository:
    @staticmethod
    def _client(write: bool) -> Any:
        injected = qdrant_module.injected_sync_client()
        if injected is not None:
            return injected
        return (
            qdrant_module.get_async_write_client()
            if write
            else qdrant_module.get_async_search_client()
        )

    @staticmethod
    async def _source() -> tuple[str, int, int]:
        """(chunk collection, vector size, generation) of the active chunk index."""
        from app.domains.vector_index.services import generation_service

        await generation_service.registry.snapshot()
        collection, target = generation_service.cached_read_target()
        return collection, int(target.vector_size), int(target.generation or 0)

    @staticmethod
    def collection_for(vector_size: int) -> str:
        base = settings.graph_document_vectors_collection
        if vector_size == settings.qdrant_vector_size:
            return base
        return f"{base}_{vector_size}"

    async def mean_vector(self, *, organization_id: UUID, document_id: UUID) -> MeanVector | None:
        """Mean of the document's chunk vectors, or ``None`` when it has none."""
        source, size, generation = await self._source()
        query_filter = build_organization_filter(
            organization_id=str(organization_id),
            document_ids=[str(document_id)],
            index_version=settings.document_index_version,
        )
        client = self._client(write=False)
        limit = int(settings.graph_similar_max_chunks)
        vectors: list[list[float]] = []
        offset: Any = None
        while len(vectors) < limit:
            points, offset = await _call(
                client.scroll,
                collection_name=source,
                scroll_filter=query_filter,
                limit=min(_SCROLL_PAGE, limit - len(vectors)),
                offset=offset,
                with_payload=["organization_id"],
                with_vectors=True,
            )
            for point in points:
                payload = getattr(point, "payload", None) or {}
                vector = getattr(point, "vector", None)
                if payload.get("organization_id") == str(organization_id) and isinstance(
                    vector, list
                ):
                    vectors.append(vector)
            if offset is None or not points:
                break
        mean = mean_of(vectors, size)
        if mean is None:
            return None
        return MeanVector(mean, hash_vector(mean), len(vectors), generation)

    async def get_stored(self, *, organization_id: UUID, document_id: UUID) -> StoredVector | None:
        _source, size, _generation = await self._source()
        try:
            found = await _call(
                self._client(write=False).retrieve,
                collection_name=self.collection_for(size),
                ids=[point_id(organization_id, document_id)],
                with_payload=True,
                with_vectors=False,
            )
        except UnexpectedResponse as exc:
            if _is_missing(exc):
                return None
            raise
        for point in found:
            payload = getattr(point, "payload", None) or {}
            if payload.get("organization_id") != str(organization_id):
                continue
            generation = payload.get("index_generation")
            return StoredVector(
                payload.get("vector_hash"), int(generation) if generation is not None else None
            )
        return None

    async def upsert(self, *, organization_id: UUID, document_id: UUID, mean: MeanVector) -> None:
        collection = self.collection_for(len(mean.values))
        await self._ensure_collection(collection, len(mean.values))
        points = [
            PointStruct(
                id=point_id(organization_id, document_id),
                vector=mean.values,
                payload={
                    "organization_id": str(organization_id),
                    "document_id": str(document_id),
                    "index_generation": mean.generation,
                    "vector_hash": mean.vector_hash,
                    "chunk_count": mean.chunk_count,
                },
            )
        ]
        try:
            await _call(
                self._client(write=True).upsert,
                collection_name=collection,
                points=points,
                wait=True,
            )
        except UnexpectedResponse as exc:
            if not _is_missing(exc):
                raise
            # The collection vanished outside this process: re-create it and retry once.
            _ensured.discard(collection)
            await self._ensure_collection(collection, len(mean.values))
            await _call(
                self._client(write=True).upsert,
                collection_name=collection,
                points=points,
                wait=True,
            )

    async def delete(self, *, organization_id: UUID, document_id: UUID) -> bool:
        """Remove the document's vector (organization filter included); False if no collection."""
        _source, size, _generation = await self._source()
        selector = FilterSelector(
            filter=build_organization_filter(
                organization_id=str(organization_id), document_ids=[str(document_id)]
            )
        )
        try:
            await _call(
                self._client(write=True).delete,
                collection_name=self.collection_for(size),
                points_selector=selector,
                wait=True,
            )
        except UnexpectedResponse as exc:
            if _is_missing(exc):
                return False
            raise
        return True

    async def neighbours(
        self,
        *,
        organization_id: UUID,
        document_id: UUID,
        limit: int,
        min_score: float,
    ) -> list[Neighbour]:
        """Most similar other documents of the organization, best first."""
        _source, size, generation = await self._source()
        client = self._client(write=False)
        try:
            response = await _call(
                client.query_points,
                collection_name=self.collection_for(size),
                query=point_id(organization_id, document_id),
                query_filter=self._search_filter(organization_id, document_id, generation),
                limit=limit,
                score_threshold=min_score,
                with_payload=["organization_id", "document_id"],
                with_vectors=False,
            )
        except UnexpectedResponse as exc:
            if _is_missing(exc):
                return []
            raise
        return self._hits(organization_id, document_id, getattr(response, "points", None))

    async def neighbours_of_many(
        self,
        *,
        organization_id: UUID,
        document_ids: Sequence[UUID],
        limit: int,
        min_score: float,
    ) -> list[list[Neighbour]]:
        """The ``neighbours`` of each document, in one request (same order)."""
        if not document_ids:
            return []
        _source, size, generation = await self._source()
        requests = [
            QueryRequest(
                query=point_id(organization_id, other),
                filter=self._search_filter(organization_id, other, generation),
                limit=limit,
                score_threshold=min_score,
                with_payload=["organization_id", "document_id"],
                with_vector=False,
            )
            for other in document_ids
        ]
        try:
            responses = await _call(
                self._client(write=False).query_batch_points,
                collection_name=self.collection_for(size),
                requests=requests,
            )
        except UnexpectedResponse as exc:
            if _is_missing(exc):
                return [[] for _ in document_ids]
            raise
        return [
            self._hits(organization_id, other, getattr(response, "points", None))
            for other, response in zip(document_ids, responses, strict=True)
        ]

    @staticmethod
    def _search_filter(organization_id: UUID, document_id: UUID, generation: int) -> Filter:
        query_filter = build_organization_filter(organization_id=str(organization_id))
        query_filter.must = [
            *(query_filter.must or []),  # type: ignore[misc]
            FieldCondition(key="index_generation", match=MatchValue(value=generation)),
        ]
        query_filter.must_not = [
            FieldCondition(key="document_id", match=MatchValue(value=str(document_id)))
        ]
        return query_filter

    @staticmethod
    def _hits(organization_id: UUID, document_id: UUID, points: Any) -> list[Neighbour]:
        found: list[Neighbour] = []
        for point in points or []:
            payload = getattr(point, "payload", None) or {}
            raw = payload.get("document_id")
            if payload.get("organization_id") != str(organization_id) or not raw:
                continue
            try:
                other = UUID(str(raw))
            except ValueError:
                continue
            if other != document_id:
                found.append(Neighbour(other, float(getattr(point, "score", 0.0))))
        return found

    async def _ensure_collection(self, collection: str, size: int) -> None:
        if collection in _ensured:
            return
        client = self._client(write=True)
        if not await _call(client.collection_exists, collection_name=collection):
            await _call(
                client.create_collection,
                collection_name=collection,
                vectors_config=VectorParams(
                    size=size, distance=qdrant_distance_to_model(settings.qdrant_distance)
                ),
            )
            await _call(
                client.create_payload_index,
                collection_name=collection,
                field_name="organization_id",
                field_schema=KeywordIndexParams(type=KeywordIndexType.KEYWORD, is_tenant=True),
            )
            await _call(
                client.create_payload_index,
                collection_name=collection,
                field_name="document_id",
                field_schema=KeywordIndexParams(type=KeywordIndexType.KEYWORD),
            )
            await _call(
                client.create_payload_index,
                collection_name=collection,
                field_name="index_generation",
                field_schema=IntegerIndexParams(type=IntegerIndexType.INTEGER),
            )
            logger.info("graph.document_vectors.collection_created", collection=collection)
        _ensured.add(collection)


def reset_ensured_cache() -> None:
    """Forget which collections were checked (tests)."""
    _ensured.clear()
