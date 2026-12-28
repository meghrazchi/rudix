"""Orchestration of the document relation API reads (R14-08).

Resolves what the caller may read (policy engine, organization scoped), asks the graph read
service for relations constrained to that set, and joins the result with Postgres file
names. A document the graph returns but Postgres does not know in the caller's organization
(stale graph data, deleted document) is dropped, so a response never names a document the
caller could not open. Errors are domain exceptions the HTTP layer maps to safe responses.
"""

from __future__ import annotations

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import select, true
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.permission_fingerprint import readable_document_ids
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.domains.documents.services.ai_restriction import visible_to_ai
from app.domains.graph.schemas.document_relation_api import (
    DocumentRef,
    GraphEdge,
    GraphNode,
    RelatedDocumentItem,
    RelatedDocumentsResponse,
    RelationGraphResponse,
    RelationGroup,
    RelationPathResponse,
)
from app.domains.graph.schemas.document_relation_reads import (
    RELATION_TYPE_WEIGHTS,
    RelationEdge,
)
from app.domains.graph.schemas.document_relations import DocumentRelationType
from app.domains.graph.services.document_relation_read_service import (
    DocumentRelationReadService,
)
from app.domains.graph.services.graph_relation_service import INACTIVE_DOCUMENT_STATUSES
from app.models.document import Document


class RelationsUnavailableError(Exception):
    """The graph is off or not reachable."""


class DocumentNotReadableError(Exception):
    """A document is missing or the caller may not view it (never says which)."""


class InvalidRelationRequestError(Exception):
    """A request value is outside the supported set (relation type, same document)."""


async def _refs(
    session: AsyncSession, organization_id: UUID, ids: Sequence[str], *, for_ai: bool
) -> dict[str, DocumentRef]:
    """File names of the given documents; only active documents of the organization."""
    uuids: list[UUID] = []
    for value in ids:
        try:
            uuids.append(UUID(str(value)))
        except ValueError:
            continue
    if not uuids:
        return {}
    rows = await session.execute(
        select(Document.id, Document.filename, Document.file_type).where(
            Document.organization_id == organization_id,
            Document.id.in_(uuids),
            Document.status.not_in(INACTIVE_DOCUMENT_STATUSES),
            visible_to_ai() if for_ai else true(),
        )
    )
    return {
        str(doc_id): DocumentRef(document_id=str(doc_id), filename=name, file_type=file_type)
        for doc_id, name, file_type in rows.all()
    }


class DocumentRelationApiService:
    def __init__(
        self, reads: DocumentRelationReadService | None = None, *, for_ai: bool = False
    ) -> None:
        self._reads = reads or DocumentRelationReadService()
        # R19-06: the agent tools leave out documents that are kept from the assistant.
        self._for_ai = for_ai

    async def _refs(
        self, session: AsyncSession, organization_id: UUID, ids: Sequence[str]
    ) -> dict[str, DocumentRef]:
        return await _refs(session, organization_id, ids, for_ai=self._for_ai)

    def _require_graph(self) -> None:
        if not self._reads.is_available():
            raise RelationsUnavailableError

    async def _allowed(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        organization_id: UUID,
        user_id: UUID,
        always: Sequence[UUID],
        ends: Sequence[UUID] | None = None,
    ) -> list[str] | None:
        """Readable ids (``None``: every document); ``always`` were authorised by the route."""
        allowed = await readable_document_ids(
            session,
            principal=principal,
            organization_id=organization_id,
            user_id=user_id,
            user_roles=list(principal.roles or []),
            max_documents=int(settings.graph_relation_readable_max_documents),
        )
        if allowed is None:
            return None
        extra = {str(doc_id) for doc_id in always}
        if ends:
            # path ends are checked directly so the readable-set cap never hides them
            checked = await readable_document_ids(
                session,
                principal=principal,
                organization_id=organization_id,
                user_id=user_id,
                user_roles=list(principal.roles or []),
                max_documents=len(ends),
                only_ids=ends,
            )
            extra |= set(checked or [])
        return sorted({*allowed, *extra})

    async def related(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        *,
        organization_id: UUID,
        user_id: UUID,
        document_id: UUID,
        types: Sequence[str] | None,
        limit: int,
        offset: int,
    ) -> RelatedDocumentsResponse:
        self._require_graph()
        allowed = await self._allowed(session, principal, organization_id, user_id, [document_id])
        wanted = offset + limit + 1
        try:
            found = await self._reads.related_documents(
                session=session,
                organization_id=organization_id,
                document_id=document_id,
                types=types,
                allowed_document_ids=allowed,
                limit=wanted,
            )
        except ValueError as exc:
            raise InvalidRelationRequestError(str(exc)) from exc
        refs = await self._refs(session, organization_id, [r.document_id for r in found])
        known = [r for r in found if r.document_id in refs]
        page = known[offset : offset + limit]
        by_type: dict[DocumentRelationType, list[RelatedDocumentItem]] = {}
        for related in page:
            item = RelatedDocumentItem.build(related, refs[related.document_id])
            by_type.setdefault(related.relation_type, []).append(item)
        groups = [
            RelationGroup(relation_type=t, count=len(items), items=items)
            for t, items in sorted(
                by_type.items(),
                key=lambda pair: (-RELATION_TYPE_WEIGHTS.get(pair[0], 0.0), pair[0]),
            )
        ]
        return RelatedDocumentsResponse(
            document_id=str(document_id),
            groups=groups,
            count=len(page),
            limit=limit,
            offset=offset,
            has_more=len(known) > offset + limit,
        )

    async def graph(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        *,
        organization_id: UUID,
        user_id: UUID,
        document_id: UUID,
        types: Sequence[str] | None,
        depth: int,
        limit: int,
    ) -> RelationGraphResponse:
        self._require_graph()
        allowed = await self._allowed(session, principal, organization_id, user_id, [document_id])
        try:
            hood = await self._reads.neighbourhood(
                session=session,
                organization_id=organization_id,
                document_ids=[document_id],
                depth=depth,
                limit=limit,
                types=types,
                allowed_document_ids=allowed,
            )
        except ValueError as exc:
            raise InvalidRelationRequestError(str(exc)) from exc
        seeds = set(hood.seed_document_ids)
        refs = await self._refs(
            session,
            organization_id,
            [*hood.seed_document_ids, *(n.document_id for n in hood.nodes)],
        )
        nodes = [
            GraphNode(document=refs[seed], hops=0, score=0.0, is_seed=True)
            for seed in hood.seed_document_ids
            if seed in refs
        ]
        nodes += [
            GraphNode(document=refs[n.document_id], hops=n.hops, score=n.score, is_seed=False)
            for n in hood.nodes
            if n.document_id in refs and n.document_id not in seeds
        ]
        edges = _edges_between(hood.edges, {node.document.document_id for node in nodes})
        linked = {e.from_document_id for e in edges} | {e.to_document_id for e in edges}
        nodes = [n for n in nodes if n.is_seed or n.document.document_id in linked]
        return RelationGraphResponse(
            document_id=str(document_id), depth=depth, nodes=nodes, edges=edges
        )

    async def path(
        self,
        session: AsyncSession,
        principal: AuthenticatedPrincipal,
        *,
        organization_id: UUID,
        user_id: UUID,
        from_document_id: UUID,
        to_document_id: UUID,
        max_hops: int,
        types: Sequence[str] | None,
    ) -> RelationPathResponse:
        self._require_graph()
        if from_document_id == to_document_id:
            raise InvalidRelationRequestError("the two documents must differ")
        ends = [from_document_id, to_document_id]
        refs = await self._refs(session, organization_id, [str(d) for d in ends])
        allowed = await self._allowed(session, principal, organization_id, user_id, [], ends)
        # Both ends must exist and be readable; the answer never tells which one is not.
        if len(refs) != 2 or (allowed is not None and not {str(d) for d in ends} <= set(allowed)):
            raise DocumentNotReadableError
        try:
            found = await self._reads.relation_path(
                session=session,
                organization_id=organization_id,
                from_document_id=from_document_id,
                to_document_id=to_document_id,
                max_hops=max_hops,
                types=types,
                allowed_document_ids=allowed,
            )
        except ValueError as exc:
            raise InvalidRelationRequestError(str(exc)) from exc
        base = RelationPathResponse(
            from_document_id=str(from_document_id),
            to_document_id=str(to_document_id),
            found=False,
            hops=0,
            documents=[],
            edges=[],
        )
        if found is None:
            return base
        path_refs = await self._refs(session, organization_id, found.document_ids)
        if len(path_refs) != len(set(found.document_ids)):
            return base  # a document on the path is unknown to Postgres: report no path
        return base.model_copy(
            update={
                "found": True,
                "hops": found.hops,
                "documents": [path_refs[doc_id] for doc_id in found.document_ids],
                "edges": [GraphEdge.build(edge) for edge in found.relations],
            }
        )


def _edges_between(edges: Sequence[RelationEdge], ids: set[str]) -> list[GraphEdge]:
    return [
        GraphEdge.build(edge)
        for edge in edges
        if edge.from_document_id in ids and edge.to_document_id in ids
    ]
