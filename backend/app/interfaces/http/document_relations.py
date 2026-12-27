"""Document relation endpoints (R14-08).

Routes:
  GET /documents/{id}/relations        — related documents grouped by relation type
  GET /documents/{id}/relations/graph  — small neighbourhood (nodes and edges)
  GET /documents/relations/path        — shortest path between two documents

Auth: ``graph:view`` permission plus view access to the document under the policy engine
(a document the caller cannot view is a 404, like every document route). Every document
in a response is one the caller may view: the readable set is a predicate of the graph
traversal. Responses are compact (file names, types, scores, a short anchor), never chunk
text. A disabled or failing graph is a safe 503 and does not affect other features.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.chat.pipeline.request_helpers import _principal_user_and_org
from app.application.graph.document_relation_api import (
    DocumentNotReadableError,
    DocumentRelationApiService,
    InvalidRelationRequestError,
    RelationsUnavailableError,
)
from app.auth.dependencies import require_document_policy_access, require_permission
from app.auth.models import AuthenticatedPrincipal
from app.auth.policy_engine import Action
from app.core.config import settings
from app.core.settings.graph import document_relations_on
from app.db.session import get_db_session
from app.domains.graph.repositories.document_relation_queries import GraphReadFailed
from app.domains.graph.schemas.document_relation_api import (
    RelatedDocumentsResponse,
    RelationGraphResponse,
    RelationPathResponse,
)
from app.domains.graph.schemas.document_relation_reads import (
    MAX_NEIGHBOURHOOD_DEPTH,
    MAX_PATH_HOPS,
)
from app.models.document import Document
from app.models.permissions import PermissionType
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/documents", tags=["document-relations"])
_service = DocumentRelationApiService()
_HANDLED = (
    InvalidRelationRequestError,
    DocumentNotReadableError,
    GraphReadFailed,
    RelationsUnavailableError,
)


def _require_graph() -> None:
    if not document_relations_on(settings):
        raise HTTPException(status_code=503, detail="enterprise_graph_disabled")


_GraphView = Annotated[
    AuthenticatedPrincipal, Depends(require_permission(PermissionType.graph_view.value))
]
_GraphOn = Annotated[None, Depends(_require_graph)]
_RateLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.chat))]
_Session = Annotated[AsyncSession, Depends(get_db_session)]
_Types = Annotated[
    list[str] | None,
    Query(max_length=8, description="Relation types to include (default: all)."),
]


def _http(exc: Exception) -> HTTPException:
    if isinstance(exc, InvalidRelationRequestError):
        return HTTPException(status_code=422, detail="invalid_relation_request")
    if isinstance(exc, DocumentNotReadableError):
        return HTTPException(status_code=404, detail="Document not found")
    return HTTPException(status_code=503, detail="enterprise_graph_unavailable")


@router.get("/relations/path", response_model=RelationPathResponse)
async def get_relation_path(
    principal: _GraphView,
    _: _GraphOn,
    _rl: _RateLimit,
    session: _Session,
    from_document_id: Annotated[UUID, Query()],
    to_document_id: Annotated[UUID, Query()],
    max_hops: Annotated[int, Query(ge=1, le=MAX_PATH_HOPS)] = MAX_PATH_HOPS,
    types: _Types = None,
) -> RelationPathResponse:
    """Shortest relation path between two readable documents (at most three hops)."""
    user_id, organization_id = _principal_user_and_org(principal)
    try:
        return await _service.path(
            session,
            principal,
            organization_id=organization_id,
            user_id=user_id,
            from_document_id=from_document_id,
            to_document_id=to_document_id,
            max_hops=max_hops,
            types=types,
        )
    except _HANDLED as exc:
        raise _http(exc) from exc


@router.get("/{document_id}/relations", response_model=RelatedDocumentsResponse)
async def get_document_relations(
    principal: _GraphView,
    document: Annotated[Document, Depends(require_document_policy_access(Action.view))],
    _: _GraphOn,
    _rl: _RateLimit,
    session: _Session,
    types: _Types = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    offset: Annotated[int, Query(ge=0, le=200)] = 0,
) -> RelatedDocumentsResponse:
    """Related documents, grouped by relation type, with reason and evidence."""
    user_id, organization_id = _principal_user_and_org(principal)
    try:
        return await _service.related(
            session,
            principal,
            organization_id=organization_id,
            user_id=user_id,
            document_id=document.id,
            types=types,
            limit=limit,
            offset=offset,
        )
    except _HANDLED as exc:
        raise _http(exc) from exc


@router.get("/{document_id}/relations/graph", response_model=RelationGraphResponse)
async def get_document_relation_graph(
    principal: _GraphView,
    document: Annotated[Document, Depends(require_document_policy_access(Action.view))],
    _: _GraphOn,
    _rl: _RateLimit,
    session: _Session,
    types: _Types = None,
    depth: Annotated[int, Query(ge=1, le=MAX_NEIGHBOURHOOD_DEPTH)] = 1,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> RelationGraphResponse:
    """Nodes and edges within one or two hops of the document (capped)."""
    user_id, organization_id = _principal_user_and_org(principal)
    try:
        return await _service.graph(
            session,
            principal,
            organization_id=organization_id,
            user_id=user_id,
            document_id=document.id,
            types=types,
            depth=depth,
            limit=limit,
        )
    except _HANDLED as exc:
        raise _http(exc) from exc
