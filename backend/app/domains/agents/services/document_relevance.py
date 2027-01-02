"""Find the documents that answer a question, for plan runs without chosen documents.

``search_documents`` with a ``question`` ranks documents by their best matching passage, over
everything the principal may read:

- the search is cut to the readable documents before it runs, so passages of other documents
  never take their places. With a ``query`` that matches file names it is cut to those files;
- an organization with more documents than ``GRAPH_RELATION_READABLE_MAX_DOCUMENTS`` is
  searched as a whole, because its access list would be incomplete;
- every hit passes the ``view`` and ``cite`` checks again, for every role also the AI
  restriction, so the cut is an optimisation and never the access check itself;
- the question is embedded once. When few documents fill all places, the search runs again
  without the documents already seen, at most ``MAX_SEARCHES`` times.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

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

MAX_SEARCHES = 3
_INDEXED = DocumentStatus.indexed.value


@dataclass(frozen=True)
class RelevantDocuments:
    documents: list[Document]
    embedding_tokens: int
    # Score of the best passage of each document that was found.
    scores: dict[UUID, float] = field(default_factory=dict)


@dataclass
class DocumentRelevanceSearch:
    documents: DocumentRepository
    retrieval: QueryRetrievalService
    session_factory: Callable[[], Any]
    qdrant_client: Any | None = None

    async def find(
        self,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        question: str,
        name_query: str | None,
        limit: int,
    ) -> RelevantDocuments:
        """At most ``limit`` indexed documents, the best match first."""
        async with self.session_factory() as session:
            scope = await self._scope(
                session,
                principal=principal,
                organization_id=organization_id,
                name_query=name_query,
            )
            hidden = await load_search_exclusions(session, organization_id=organization_id)
        if scope is not None and not scope:
            return RelevantDocuments(documents=[], embedding_tokens=0)

        found: list[Document] = []
        seen: list[UUID] = []
        scores: dict[UUID, float] = {}
        vector: Sequence[float] | None = None
        tokens = 0
        top_k = max(settings.retrieval_initial_top_k, limit)
        for _ in range(MAX_SEARCHES):
            with excluded_from_search((*hidden, *map(str, seen))):
                if vector is None:
                    first = await self.retrieval.embed_and_retrieve(
                        question=question,
                        organization_id=organization_id,
                        document_ids=scope,
                        initial_top_k=top_k,
                        qdrant_client=self.qdrant_client,
                        index_versions=settings.active_index_versions,
                    )
                    vector, tokens = first.query_vector, first.embedding_prompt_tokens
                    candidates = first.candidates
                else:
                    candidates = await self._search_again(vector, organization_id, scope, top_k)
            for hit in candidates:
                scores[hit.document_id] = max(
                    hit.similarity_score, scores.get(hit.document_id, 0.0)
                )
            ranked = [
                document_id
                for document_id in dict.fromkeys(hit.document_id for hit in candidates)
                if document_id not in seen
            ]
            seen.extend(ranked)
            async with self.session_factory() as session:
                found.extend(await self._readable(session, principal, organization_id, ranked))
            if len(found) >= limit or len(candidates) < top_k or not ranked:
                break
        return RelevantDocuments(documents=found[:limit], embedding_tokens=tokens, scores=scores)

    async def _search_again(
        self,
        vector: Sequence[float],
        organization_id: UUID,
        scope: list[UUID] | None,
        top_k: int,
    ) -> list[RetrievedCandidate]:
        with tenant_context_scope(organization_id):
            return await self.retrieval.aretrieve_candidates(
                query_vector=list(vector),
                organization_id=organization_id,
                document_ids=scope,
                initial_top_k=top_k,
                qdrant_client=self.qdrant_client,
                index_versions=settings.active_index_versions,
            )

    async def _scope(
        self,
        session: AsyncSession,
        *,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        name_query: str | None,
    ) -> list[UUID] | None:
        """The documents to search in; ``None`` for the whole organization."""
        # Imported here: the application layer imports the agent services.
        from app.application.chat.permission_fingerprint import readable_document_ids

        cap = settings.graph_relation_readable_max_documents
        named: list[UUID] | None = None
        if name_query:
            matches = await self.documents.list_documents(
                session,
                organization_id=organization_id,
                status=_INDEXED,
                filename_query=name_query,
                limit=cap,
                sort_by="updated_at",
            )
            named = [document.id for document in matches] or None
        if named is None:
            total = await self.documents.count_documents(session, organization_id=organization_id)
            if total == 0:
                return []
            if total > cap:
                return None
        readable = await readable_document_ids(
            session,
            principal=principal,
            organization_id=organization_id,
            user_id=UUID(principal.user_id),
            user_roles=list(principal.roles or []),
            max_documents=cap,
            only_ids=named,
            for_ai=True,
        )
        if readable is None:  # owners and admins read every document
            return named
        return [UUID(document_id) for document_id in readable]

    async def _readable(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        ranked: list[UUID],
    ) -> list[Document]:
        rows = await self.documents.get_documents_by_ids(
            session, document_ids=ranked, organization_id=organization_id
        )
        by_id = {document.id: document for document in rows if document.status == _INDEXED}
        allowed = [by_id[document_id] for document_id in ranked if document_id in by_id]
        for action in (Action.view, Action.cite):
            allowed = await filter_authorized_documents(
                session,
                principal=principal,
                organization_id=organization_id,
                documents=allowed,
                action=action,
            )
        return allowed
