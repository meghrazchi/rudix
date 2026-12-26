from __future__ import annotations

import asyncio
import inspect
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.clients import qdrant_client as qdrant_module
from app.core.config import settings
from app.core.llm_call_context import llm_task
from app.core.tracing_context import operation_span, tracing_active
from app.db.tenant_context import tenant_context_scope
from app.domains.ai.providers.protocols import EmbeddingProvider, EmbeddingRequest
from app.domains.chat.services import query_index_target
from app.domains.documents.services.ai_restriction import search_exclusions
from app.domains.documents.services.qdrant_filters import build_organization_filter
from app.domains.vector_index.services.generation_service import cached_read_target


class QdrantClientLike(Protocol):
    def search(self, **kwargs: object) -> list[Any]: ...

    def query_points(self, **kwargs: object) -> Any: ...


@dataclass(frozen=True)
class RetrievedCandidate:
    document_id: UUID
    chunk_id: UUID
    filename: str
    page_number: int | None
    text: str
    similarity_score: float
    section_path: str | None = None
    chunk_level: int = 0
    parent_chunk_id: UUID | None = None
    parent_text: str | None = None
    chunk_type: str = "text"


@dataclass(frozen=True)
class QueryRetrievalResult:
    embedding_model: str
    embedding_prompt_tokens: int
    query_vector: list[float]
    candidates: list[RetrievedCandidate]


def _is_async_client(client: Any) -> bool:
    return inspect.iscoroutinefunction(getattr(client, "query_points", None))


class QueryRetrievalService:
    def __init__(
        self,
        *,
        embedding_model: str | None = None,
        qdrant_collection: str | None = None,
        vector_size: int | None = None,
        embedding_provider: EmbeddingProvider | None = None,
        qdrant_client: QdrantClientLike | None = None,
        session_factory: Callable[[], AsyncSession] | None = None,
    ) -> None:
        # None follows the active vector index generation (R06-08); in legacy mode that is
        # the default embedding model (GEMINI_EMBEDDING_MODEL for Gemini, else
        # OPENAI_EMBEDDING_MODEL), QDRANT_COLLECTION and QDRANT_VECTOR_SIZE.
        self._embedding_model = embedding_model.strip() if embedding_model else None
        self._qdrant_collection = qdrant_collection.strip() if qdrant_collection else None
        self._vector_size = vector_size or None
        self._embedding_provider = embedding_provider
        self._qdrant_client = qdrant_client
        self._session_factory = session_factory

    @property
    def embedding_model(self) -> str:
        if self._embedding_model is not None:
            return self._embedding_model
        own = self._org_target()
        if own is not None:
            return own.embedding_model
        return cached_read_target()[1].embedding_model

    @embedding_model.setter
    def embedding_model(self, value: str) -> None:
        self._embedding_model = value.strip()

    @property
    def qdrant_collection(self) -> str:
        if self._qdrant_collection is not None:
            return self._qdrant_collection
        own = self._org_target()
        if own is not None:
            return own.collection_name
        return cached_read_target()[0]

    @qdrant_collection.setter
    def qdrant_collection(self, value: str) -> None:
        self._qdrant_collection = value.strip()

    @property
    def vector_size(self) -> int:
        if self._vector_size is not None:
            return self._vector_size
        own = self._org_target()
        if own is not None:
            return own.vector_size
        return cached_read_target()[1].vector_size

    @vector_size.setter
    def vector_size(self, value: int) -> None:
        self._vector_size = int(value)

    def _org_target(self) -> Any:
        """The active generation of the tenant's own index (R11-08), or None.

        Explicit constructor values win over it, as over the platform registry.
        """
        return query_index_target.org_read_target(self._qdrant_collection)

    async def refresh_index_target(self) -> None:
        """Load the generation registry (TTL cache) before reading model or collection; with
        organization keys on, also the tenant's own index (R11-08)."""
        await query_index_target.refresh()

    def _collection_label(self, query_vector: Sequence[float]) -> str | None:
        """The search collection as a span attribute; None while tracing is off."""
        if not tracing_active():
            return None
        try:
            return self.search_collection(query_vector)
        except Exception:
            return None

    def search_collection(self, query_vector: Sequence[float]) -> str:
        """Collection to search with this vector (R06-08).

        An explicit ``qdrant_collection`` wins. Otherwise the active generation, or the
        retired or building generation whose dimension the vector has: a refresh of the
        shared registry between this query's embedding and its search (a swap or rollback)
        must not send a vector to a collection of another dimension.
        """
        if self._qdrant_collection is not None:
            return self._qdrant_collection
        return query_index_target.search_collection(query_vector)

    def target_embedding_provider(self) -> EmbeddingProvider:
        """The provider that embeds with ``embedding_model`` (topic detectors, R19-05)."""
        return self._provider_for_target()

    def _provider_for_target(self) -> EmbeddingProvider:
        """The tenant's own generation's provider when it is not the platform embedding
        provider (R11-08), else the usual resolution (injected, proxy, or factory)."""
        own = query_index_target.own_provider(self._org_target())
        return own if own is not None else self._resolve_embedding_provider()

    def _resolve_embedding_provider(self) -> EmbeddingProvider:
        if self._embedding_provider is None:
            from app.domains.ai.providers.factory import default_provider_factory

            self._embedding_provider = default_provider_factory.get_embedding_provider()
        return self._embedding_provider

    def _resolve_qdrant_client(self) -> QdrantClientLike:
        if self._qdrant_client is None:
            if qdrant_module.qdrant_client is None:
                qdrant_module.init_qdrant()
            if qdrant_module.qdrant_client is None:
                raise RuntimeError("Qdrant client is not initialized")
            self._qdrant_client = qdrant_module.qdrant_client
        return self._qdrant_client

    def _resolve_async_path_client(self) -> Any:
        """Injected client (constructor or module override), else the async search client."""
        if self._qdrant_client is not None:
            return self._qdrant_client
        injected = qdrant_module.injected_sync_client()
        if injected is not None:
            return injected
        return qdrant_module.get_async_search_client()

    async def embed_query(
        self,
        *,
        question: str,
        provider: EmbeddingProvider | None = None,
        embedding_model: str | None = None,
        vector_size: int | None = None,
    ) -> tuple[list[float], int]:
        """Embed the question; ``embedding_model`` and ``vector_size`` pin the target."""
        if not question.strip():
            raise ValueError("question is required")

        if embedding_model is None or vector_size is None:
            await self.refresh_index_target()
        # Read once, before the provider call: another request may refresh the shared
        # registry while this one awaits the provider (R06-08).
        model = embedding_model or self.embedding_model
        expected_size = vector_size or self.vector_size
        embedding_provider = provider or self._provider_for_target()
        with llm_task("query_embedding"):
            response = await embedding_provider.embed(
                EmbeddingRequest(texts=[question], model=model)
            )
        if not response.vectors:
            raise RuntimeError("Embedding response did not include vectors")

        vector = response.vectors[0]
        if len(vector) != expected_size:
            raise RuntimeError(
                f"Embedding dimension mismatch: expected {expected_size}, got {len(vector)}"
            )
        return vector, response.prompt_tokens

    @staticmethod
    def _query_filter(
        *,
        organization_id: UUID,
        document_ids: list[UUID] | None,
        index_version: str | None,
        index_versions: Sequence[str] | None,
    ) -> object:
        return build_organization_filter(
            organization_id=str(organization_id),
            document_ids=[str(document_id) for document_id in document_ids]
            if document_ids is not None
            else None,
            index_version=index_version,
            index_versions=index_versions,
            exclude_document_ids=search_exclusions(),
        )

    def retrieve_candidates(
        self,
        *,
        query_vector: list[float],
        organization_id: UUID,
        document_ids: list[UUID] | None,
        initial_top_k: int,
        index_version: str | None = None,
        qdrant_client: QdrantClientLike | None = None,
        index_versions: Sequence[str] | None = None,
    ) -> list[RetrievedCandidate]:
        """Synchronous search (scripts, evaluation, safety scoring); payload parent text."""
        if initial_top_k < 1:
            raise ValueError("initial_top_k must be at least 1")
        if document_ids is not None and len(document_ids) == 0:
            return []

        query_filter = self._query_filter(
            organization_id=organization_id,
            document_ids=document_ids,
            index_version=index_version,
            index_versions=index_versions,
        )
        client = qdrant_client or self._resolve_qdrant_client()
        with tenant_context_scope(organization_id):
            results = self._search_results(
                qdrant_client=client,
                query_vector=query_vector,
                query_filter=query_filter,
                limit=initial_top_k,
            )
        return self._to_candidates(results, organization_id, document_ids)

    async def aretrieve_candidates(
        self,
        *,
        query_vector: list[float],
        organization_id: UUID,
        document_ids: list[UUID] | None,
        initial_top_k: int,
        index_version: str | None = None,
        qdrant_client: QdrantClientLike | None = None,
        index_versions: Sequence[str] | None = None,
    ) -> list[RetrievedCandidate]:
        """Request-path search through ``AsyncQdrantClient`` (R06-07).

        A sync client (an injected ``QdrantClientLike``) runs in a thread, as all searches
        did before. With ``QDRANT_STORE_PARENT_TEXT=false`` parent text missing from the
        payload is read from ``document_chunks`` (``resolve_parent_texts``).
        """
        if initial_top_k < 1:
            raise ValueError("initial_top_k must be at least 1")
        if document_ids is not None and len(document_ids) == 0:
            return []

        # R11-08: the search collection follows the organization's own index.
        with tenant_context_scope(organization_id):
            candidates = await self._asearch(
                query_vector=query_vector,
                organization_id=organization_id,
                document_ids=document_ids,
                initial_top_k=initial_top_k,
                index_version=index_version,
                qdrant_client=qdrant_client,
                index_versions=index_versions,
            )
        if settings.qdrant_store_parent_text:
            return candidates
        return await self.resolve_parent_texts(candidates, organization_id=organization_id)

    async def _asearch(
        self,
        *,
        query_vector: list[float],
        organization_id: UUID,
        document_ids: list[UUID] | None,
        initial_top_k: int,
        index_version: str | None,
        qdrant_client: QdrantClientLike | None,
        index_versions: Sequence[str] | None,
    ) -> list[RetrievedCandidate]:
        await self.refresh_index_target()
        client = qdrant_client or self._resolve_async_path_client()
        # R08-10: one span per vector search; the collection name only, never the vector.
        with operation_span(
            "rudix.qdrant.search",
            attributes={"rudix.qdrant.collection": self._collection_label(query_vector)},
        ):
            if not _is_async_client(client):
                candidates = await asyncio.to_thread(
                    self.retrieve_candidates,
                    query_vector=query_vector,
                    organization_id=organization_id,
                    document_ids=document_ids,
                    initial_top_k=initial_top_k,
                    index_version=index_version,
                    qdrant_client=client,
                    index_versions=index_versions,
                )
            else:
                candidates = await self._search_async(
                    client,
                    query_vector=query_vector,
                    organization_id=organization_id,
                    document_ids=document_ids,
                    initial_top_k=initial_top_k,
                    index_version=index_version,
                    index_versions=index_versions,
                )
        return candidates

    async def _search_async(
        self,
        client: Any,
        *,
        query_vector: list[float],
        organization_id: UUID,
        document_ids: list[UUID] | None,
        initial_top_k: int,
        index_version: str | None,
        index_versions: Sequence[str] | None,
    ) -> list[RetrievedCandidate]:
        query_filter = self._query_filter(
            organization_id=organization_id,
            document_ids=document_ids,
            index_version=index_version,
            index_versions=index_versions,
        )
        response = await client.query_points(
            collection_name=self.search_collection(query_vector),
            query=query_vector,
            query_filter=query_filter,
            limit=initial_top_k,
            with_payload=True,
            with_vectors=False,
        )
        points = getattr(response, "points", None)
        if points is None:
            raise RuntimeError("Qdrant query_points returned no points")
        return self._to_candidates(list(points), organization_id, document_ids)

    async def resolve_parent_texts(
        self, candidates: list[RetrievedCandidate], *, organization_id: UUID
    ) -> list[RetrievedCandidate]:
        """Fill ``parent_text`` of child candidates from ``document_chunks`` (R06-07).

        One batched query in a short session, bound to the organisation and joined to
        ``documents.organization_id``, so a parent of another organisation is never read.
        """
        wanted = {
            c.parent_chunk_id
            for c in candidates
            if c.chunk_level == 1 and c.parent_chunk_id is not None and not c.parent_text
        }
        if not wanted:
            return candidates

        from app.db.tenant_context import tenant_context_scope
        from app.models.document import Document, DocumentChunk

        factory = self._session_factory
        if factory is None:
            from app.db.session import SessionLocal

            factory = SessionLocal
        statement = (
            select(DocumentChunk.id, DocumentChunk.text)
            .join(Document, Document.id == DocumentChunk.document_id)
            .where(DocumentChunk.id.in_(list(wanted)), Document.organization_id == organization_id)
        )
        with tenant_context_scope(organization_id):
            async with factory() as session:
                rows = (await session.execute(statement)).all()
        texts = {row[0]: str(row[1]).strip() for row in rows if row[1]}
        return [
            replace(c, parent_text=texts[c.parent_chunk_id])
            if c.parent_chunk_id in texts and not c.parent_text
            else c
            for c in candidates
        ]

    def _to_candidates(
        self,
        results: list[Any],
        organization_id: UUID,
        document_ids: list[UUID] | None,
    ) -> list[RetrievedCandidate]:
        normalized_organization_id = str(organization_id)
        normalized_document_ids = (
            {str(document_id) for document_id in document_ids}
            if document_ids is not None
            else set()
        )
        candidates: list[RetrievedCandidate] = []
        for result in results:
            payload = getattr(result, "payload", None) or {}
            payload_org = str(payload.get("organization_id", "")).strip()
            if payload_org != normalized_organization_id:
                continue

            try:
                document_id = UUID(str(payload["document_id"]))
                chunk_id = UUID(str(payload["chunk_id"]))
            except (KeyError, TypeError, ValueError):
                continue

            if normalized_document_ids and str(document_id) not in normalized_document_ids:
                continue

            filename = str(payload.get("filename", "")).strip()
            text = str(payload.get("text", "")).strip()
            if not filename or not text:
                continue

            raw_page_number = payload.get("page_number")
            page_number = (
                raw_page_number
                if isinstance(raw_page_number, int) and raw_page_number >= 1
                else None
            )
            similarity_score = float(getattr(result, "score", 0.0) or 0.0)
            section_path = str(payload.get("section_path") or "").strip() or None
            chunk_level = int(payload.get("chunk_level") or 0)
            parent_chunk_id: UUID | None = None
            raw_parent_id = payload.get("parent_chunk_id")
            if raw_parent_id:
                try:
                    parent_chunk_id = UUID(str(raw_parent_id))
                except (TypeError, ValueError):
                    parent_chunk_id = None
            parent_text = str(payload.get("parent_text") or "").strip() or None
            chunk_type = str(payload.get("chunk_type") or "text").strip() or "text"
            if chunk_type not in ("text", "table", "image"):
                chunk_type = "text"

            candidates.append(
                RetrievedCandidate(
                    document_id=document_id,
                    chunk_id=chunk_id,
                    filename=filename,
                    page_number=page_number,
                    text=text,
                    similarity_score=similarity_score,
                    section_path=section_path,
                    chunk_level=chunk_level,
                    parent_chunk_id=parent_chunk_id,
                    parent_text=parent_text,
                    chunk_type=chunk_type,
                )
            )

        return candidates

    async def embed_and_retrieve(
        self,
        *,
        question: str,
        organization_id: UUID,
        document_ids: list[UUID] | None,
        initial_top_k: int,
        index_version: str | None = None,
        provider: EmbeddingProvider | None = None,
        qdrant_client: QdrantClientLike | None = None,
        index_versions: Sequence[str] | None = None,
    ) -> QueryRetrievalResult:
        # R11-08: callers outside the chat pipeline (agent tools, MCP) may run without the
        # tenant bound; the organization's own index and embedding model depend on it.
        with tenant_context_scope(organization_id):
            if provider is None:
                # R12-08: agent tools share the chat pipeline's query-embedding cache.
                from app.domains.chat.services.query_embedding_cache import embed_query_cached

                cached = await embed_query_cached(
                    self, organization_id=organization_id, question=question
                )
                query_vector, prompt_tokens = cached.vector, cached.prompt_tokens
            else:
                query_vector, prompt_tokens = await self.embed_query(
                    question=question,
                    provider=provider,
                )
            candidates = await self.aretrieve_candidates(
                query_vector=query_vector,
                organization_id=organization_id,
                document_ids=document_ids,
                initial_top_k=initial_top_k,
                index_version=index_version,
                qdrant_client=qdrant_client,
                index_versions=index_versions,
            )
            embedding_model = self.embedding_model
        return QueryRetrievalResult(
            embedding_model=embedding_model,
            embedding_prompt_tokens=prompt_tokens,
            query_vector=query_vector,
            candidates=candidates,
        )

    def _search_results(
        self,
        *,
        qdrant_client: QdrantClientLike,
        query_vector: list[float],
        query_filter: object,
        limit: int,
    ) -> list[Any]:
        search_method = getattr(qdrant_client, "search", None)
        if callable(search_method):
            return list(
                search_method(
                    collection_name=self.search_collection(query_vector),
                    query_vector=query_vector,
                    query_filter=query_filter,
                    limit=limit,
                    with_payload=True,
                    with_vectors=False,
                )
            )

        query_points_method = getattr(qdrant_client, "query_points", None)
        if callable(query_points_method):
            response = query_points_method(
                collection_name=self.search_collection(query_vector),
                query=query_vector,
                query_filter=query_filter,
                limit=limit,
                with_payload=True,
                with_vectors=False,
            )
            points = getattr(response, "points", None)
            if points is None:
                raise RuntimeError("Qdrant query_points returned no points")
            return list(points)

        raise AttributeError("Qdrant client has neither 'search' nor 'query_points'")
