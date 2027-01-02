"""The reading step: the passages of every document that matter for the task.

Documents are searched one by one and at the same time, so a long document never takes the
places of a short one. Nothing is summarized here: the report is written from the original
passages, which is more accurate and needs no model call per document. Passages that match far
worse than the best one of their document are left out: they cost tokens and distract.

Only chunk ids and scores leave this step. The text is loaded again by id, with the access
check of that moment, when a section is written (``ToolLoopFinalAnswer.grounded_request``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.core.config import settings
from app.db.tenant_context import tenant_context_scope
from app.domains.agents.services.document_access import filter_authorized_documents
from app.domains.chat.services.query_retrieval_service import (
    QueryRetrievalService,
    RetrievedCandidate,
)
from app.domains.documents.repositories.documents import DocumentRepository
from app.domains.documents.services.ai_restriction import (
    excluded_from_search,
    load_search_exclusions,
)
from app.models.document import Document
from app.models.enums import DocumentStatus

MIN_PASSAGES = 2
MAX_PASSAGES = 12
# A passage below this share of its document's best score is left out (never the first two).
MIN_RELATIVE_SCORE = 0.5


def passages_per_document(documents: int) -> int:
    """Few documents are read more closely; many share the same total."""
    share = settings.agent_workflow_max_passages // max(documents, 1)
    return max(MIN_PASSAGES, min(MAX_PASSAGES, share))


def worth_reading(hits: list[RetrievedCandidate]) -> list[RetrievedCandidate]:
    """The hits of one document, the best first, without those far behind the best."""
    floor = hits[0].similarity_score * MIN_RELATIVE_SCORE if hits else 0.0
    return [
        hit
        for position, hit in enumerate(hits)
        if position < MIN_PASSAGES or hit.similarity_score >= floor
    ]


@dataclass
class DocumentReader:
    documents: DocumentRepository
    retrieval: QueryRetrievalService
    session_factory: Callable[[], Any]
    qdrant_client: Any | None = None

    async def read(
        self,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        question: str,
        document_ids: list[UUID],
    ) -> tuple[dict[str, Any], int]:
        """The reading, and the tokens of embedding the question."""
        async with self.session_factory() as session:
            readable = await self._readable(session, principal, organization_id, document_ids)
            hidden = await load_search_exclusions(session, organization_id=organization_id)
        if not readable:
            return {"documents": [], "passages": [], "left_out": len(document_ids)}, 0
        ids = [document.id for document in readable]
        with excluded_from_search(hidden):
            first = await self.retrieval.embed_and_retrieve(
                question=question,
                organization_id=organization_id,
                document_ids=ids,
                initial_top_k=settings.retrieval_initial_top_k,
                qdrant_client=self.qdrant_client,
                index_versions=settings.active_index_versions,
            )
            chosen = _best(readable, first.candidates, settings.agent_workflow_max_documents)
            found = await self._passages(
                vector=list(first.query_vector),
                organization_id=organization_id,
                document_ids=[document.id for document in chosen],
            )
        return {
            "documents": [
                {
                    "document_id": str(document.id),
                    "filename": document.filename,
                    "passages": len(hits),
                }
                for document, hits in zip(chosen, found, strict=True)
            ],
            "passages": [
                {"chunk_id": str(hit.chunk_id), "similarity_score": round(hit.similarity_score, 4)}
                for hits in found
                for hit in hits
            ],
            "left_out": len(document_ids) - len(chosen),
        }, first.embedding_prompt_tokens

    async def _readable(
        self,
        session: Any,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        document_ids: list[UUID],
    ) -> list[Document]:
        """The indexed documents the person may cite, in the given order."""
        rows = await self.documents.get_documents_by_ids(
            session, document_ids=document_ids, organization_id=organization_id
        )
        by_id = {row.id: row for row in rows if row.status == DocumentStatus.indexed.value}
        return await filter_authorized_documents(
            session,
            principal=principal,
            organization_id=organization_id,
            documents=[by_id[item] for item in document_ids if item in by_id],
            action=Action.cite,
        )

    async def _passages(
        self, *, vector: list[float], organization_id: UUID, document_ids: list[UUID]
    ) -> list[list[RetrievedCandidate]]:
        limit = passages_per_document(len(document_ids))
        slots = asyncio.Semaphore(settings.agent_max_parallel_tool_calls)

        async def one(document_id: UUID) -> list[RetrievedCandidate]:
            async with slots:
                hits = await self.retrieval.aretrieve_candidates(
                    query_vector=vector,
                    organization_id=organization_id,
                    document_ids=[document_id],
                    initial_top_k=limit,
                    qdrant_client=self.qdrant_client,
                    index_versions=settings.active_index_versions,
                )
            return worth_reading(hits[:limit])

        with tenant_context_scope(organization_id):
            return list(await asyncio.gather(*(one(item) for item in document_ids)))


def _best(documents: list[Document], hits: list[RetrievedCandidate], limit: int) -> list[Document]:
    """At most ``limit`` documents: all of them in their order, or the best matches first."""
    if len(documents) <= limit:
        return documents
    found = dict.fromkeys(hit.document_id for hit in hits)
    rank = {document_id: position for position, document_id in enumerate(found)}
    return sorted(documents, key=lambda item: rank.get(item.id, len(rank)))[:limit]
