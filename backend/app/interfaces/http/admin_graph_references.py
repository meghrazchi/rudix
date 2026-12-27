"""Admin review of references found in document text (R14-05).

Routes:
  GET  /admin/graph/reference-candidates                — list references (default: pending)
  POST /admin/graph/reference-candidates/{id}/decision  — approve or reject a pending one

Auth: owner or admin of the organization. Every query is scoped to the caller's
organization, so a candidate of another organization is a 404. Responses carry document
ids, file names and the matched anchor (at most 200 characters), never document text.
Approving makes the reference a ``REFERENCES`` edge; the source document's relation sync is
queued in the same transaction.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.graph.relation_events import request_relation_sync
from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.logging import get_logger
from app.core.settings.graph import document_relations_on
from app.db.session import get_db_session
from app.domains.admin.audit_events import GRAPH_REFERENCE_DECIDED
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.graph.schemas.document_references import (
    ReferenceCandidateList,
    ReferenceDecisionRequest,
    ReferenceDecisionResponse,
    ReferenceStatusFilter,
)
from app.domains.graph.services.reference_review_service import (
    ReferenceAlreadyDecidedError,
    ReferenceNotFoundError,
    ReferenceReviewService,
)
from app.models.enums import OrganizationRole
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/admin/graph", tags=["admin-graph"])

_audit_log_service = AuditLogService()
_logger = get_logger("events.graph_references")


def _require_graph_enabled() -> None:
    if not document_relations_on(settings):
        raise HTTPException(status_code=503, detail="enterprise_graph_disabled")


def _service() -> ReferenceReviewService:
    return ReferenceReviewService()


def _org_id(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(principal.organization_id)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=403, detail="invalid_organization_context") from exc


def _user_id(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.user_id)
    except (TypeError, ValueError):
        return None


_Admin = Annotated[
    AuthenticatedPrincipal,
    Depends(require_roles(OrganizationRole.owner.value, OrganizationRole.admin.value)),
]
_RateLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]
_Service = Annotated[ReferenceReviewService, Depends(_service)]
_Session = Annotated[AsyncSession, Depends(get_db_session)]
_GraphOn = Annotated[None, Depends(_require_graph_enabled)]


@router.get("/reference-candidates", response_model=ReferenceCandidateList)
async def list_reference_candidates(
    principal: _Admin,
    _: _GraphOn,
    _rl: _RateLimit,
    service: _Service,
    session: _Session,
    status: Annotated[ReferenceStatusFilter, Query()] = "pending",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=100_000)] = 0,
) -> ReferenceCandidateList:
    """References of the organization in one status; ``pending`` are the candidates."""
    return await service.list_candidates(
        session, _org_id(principal), status=status, limit=limit, offset=offset
    )


@router.post("/reference-candidates/{reference_id}/decision")
async def decide_reference_candidate(
    request: Request,
    reference_id: UUID,
    body: ReferenceDecisionRequest,
    principal: _Admin,
    _: _GraphOn,
    _rl: _RateLimit,
    service: _Service,
    session: _Session,
) -> ReferenceDecisionResponse:
    """Approve (becomes a ``REFERENCES`` edge) or reject a pending candidate."""
    organization_id = _org_id(principal)
    actor_id = _user_id(principal)
    approve = body.decision == "approve"
    try:
        result = await service.decide(
            session, organization_id, reference_id, approve=approve, reviewer_id=actor_id
        )
    except ReferenceNotFoundError as exc:
        raise HTTPException(status_code=404, detail="reference_not_found") from exc
    except ReferenceAlreadyDecidedError as exc:
        raise HTTPException(status_code=409, detail="reference_already_decided") from exc
    await request_relation_sync(session, result.affected_documents, reason="reference_decision")
    await _audit_log_service.record(
        session,
        organization_id=organization_id,
        user_id=actor_id,
        action=GRAPH_REFERENCE_DECIDED,
        resource_type="document_reference",
        resource_id=reference_id,
        request_id=getattr(request.state, "request_id", None),
        metadata={
            "decision": body.decision,
            "source_document_id": str(result.candidate.source_document_id),
            "target_document_id": str(result.candidate.target_document_id),
            "closed_siblings": result.closed_siblings,
        },
    )
    await session.commit()
    _logger.info(
        "graph.reference.decided",
        organization_id=str(organization_id),
        reference_id=str(reference_id),
        decision=body.decision,
    )
    return ReferenceDecisionResponse(
        candidate=result.candidate, closed_siblings=result.closed_siblings
    )
