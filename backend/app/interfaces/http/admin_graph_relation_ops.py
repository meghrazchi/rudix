"""Admin operations on the document relation graph (R14-08).

Routes:
  POST /admin/graph/relations/backfill  — start the relation backfill; returns a job id
  GET  /admin/graph/relations/status    — relations per type, last change, sync failures

Auth: owner or admin of the organization; everything is scoped to the caller's
organization. Included before ``admin_graph_relations`` so the fixed paths win over its
``/relations/{relation_id}`` routes. Responses hold counts and ids only.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.application import outbox
from app.application.graph.relation_backfill import announce_backfill, start_backfill
from app.application.graph.relation_status import relation_status
from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.core.config import settings
from app.core.logging import get_logger
from app.core.settings.graph import document_relations_on
from app.db.session import get_db_session
from app.domains.admin.audit_events import GRAPH_RELATIONS_BACKFILL_STARTED
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.graph.schemas.relation_admin import BackfillStartedResponse, RelationStatusResponse
from app.models.enums import OrganizationRole
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/admin/graph/relations", tags=["admin-graph"])

_audit_log_service = AuditLogService()
_logger = get_logger("events.graph_relation_ops")


def _require_graph_enabled() -> None:
    if not document_relations_on(settings):
        raise HTTPException(status_code=503, detail="enterprise_graph_disabled")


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
_Session = Annotated[AsyncSession, Depends(get_db_session)]
_GraphOn = Annotated[None, Depends(_require_graph_enabled)]


@router.get("/status", response_model=RelationStatusResponse)
async def get_relation_status(
    principal: _Admin, _: _GraphOn, _rl: _RateLimit, session: _Session
) -> RelationStatusResponse:
    """Relation counts per type, last change and relation sync outcomes of the organization."""
    return await relation_status(session, _org_id(principal))


@router.post("/backfill", response_model=BackfillStartedResponse, status_code=202)
async def start_relation_backfill(
    request: Request, principal: _Admin, _: _GraphOn, _rl: _RateLimit, session: _Session
) -> BackfillStartedResponse:
    """Queue the relation backfill of the organization's indexed documents."""
    organization_id = _org_id(principal)
    job_id = await start_backfill(session, organization_id)
    await _audit_log_service.record(
        session,
        organization_id=organization_id,
        user_id=_user_id(principal),
        action=GRAPH_RELATIONS_BACKFILL_STARTED,
        resource_type="graph_relation_backfill",
        resource_id=job_id,
        request_id=getattr(request.state, "request_id", None),
        metadata={},
    )
    await session.commit()
    try:
        await announce_backfill(session, organization_id, job_id)
    except Exception as exc:  # the job is committed; progress is best effort
        _logger.warning(
            "graph.relations.backfill.announce_failed",
            organization_id=str(organization_id),
            error_type=type(exc).__name__,
        )
    await outbox.publish_after_commit(session)
    _logger.info(
        "graph.relations.backfill.started",
        organization_id=str(organization_id),
        job_id=str(job_id),
    )
    return BackfillStartedResponse(job_id=str(job_id))
