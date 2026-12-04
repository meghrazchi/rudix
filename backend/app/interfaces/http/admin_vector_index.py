"""Admin vector index status (R06-08).

GET /admin/vector-index/status — read-only: active embedding model, a building
generation, and the caller's organisation's reindex progress. Build, swap, and rollback
of the platform index are operator commands (``scripts/vector_index.py``).

R11-08, owner only (``model_credentials:view`` / ``:manage``), and only while organization
keys are on (else ``404``):

- GET /admin/vector-index/embedding — the organization's embedding provider and model,
  which key embeds (organization or platform), a running switch and its progress, and what
  to do when no key can embed (Anthropic has no embeddings).
- PUT /admin/vector-index/embedding — choose another provider and model: a new generation
  is built on the reindex queue while the current one keeps serving queries.
"""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.admin import org_embedding
from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.db.session import get_db_session
from app.domains.vector_index.schemas.org_embedding import (
    OrgEmbeddingChangeRequest,
    OrgEmbeddingChangeResponse,
    OrgEmbeddingStatusResponse,
)
from app.domains.vector_index.schemas.vector_index import VectorIndexStatusResponse
from app.domains.vector_index.services.org_embedding_service import OrgEmbeddingChangeError
from app.domains.vector_index.services.status_service import organization_status
from app.models.enums import OrganizationRole
from app.models.permissions import PermissionType
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(prefix="/admin/vector-index", tags=["admin-vector-index"])

_AdminRoles = Annotated[
    AuthenticatedPrincipal,
    Depends(require_roles(OrganizationRole.owner.value, OrganizationRole.admin.value)),
]
_RateLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]
_DB = Annotated[AsyncSession, Depends(get_db_session)]
_OwnerView = Annotated[
    AuthenticatedPrincipal,
    Depends(require_owner_permission(PermissionType.model_credentials_view.value)),
]
_OwnerManage = Annotated[
    AuthenticatedPrincipal,
    Depends(require_owner_permission(PermissionType.model_credentials_manage.value)),
]


def _org_id(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.organization_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid organization context"
        ) from exc


@router.get("/status", response_model=VectorIndexStatusResponse)
async def get_vector_index_status(
    principal: _AdminRoles, _: _RateLimit, db: _DB
) -> VectorIndexStatusResponse:
    return await organization_status(db, organization_id=_org_id(principal))


def _http_error(exc: OrgEmbeddingChangeError) -> HTTPException:
    return HTTPException(status_code=exc.status_code, detail=exc.code)


def _user_id(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(str(principal.user_id))
    except ValueError:
        return None


@router.get("/embedding", response_model=OrgEmbeddingStatusResponse)
async def get_org_embedding(
    principal: _OwnerView, _: _RateLimit, db: _DB
) -> OrgEmbeddingStatusResponse:
    try:
        return await org_embedding.get_status(db, organization_id=_org_id(principal))
    except OrgEmbeddingChangeError as exc:
        raise _http_error(exc) from None


@router.put("/embedding", response_model=OrgEmbeddingChangeResponse)
async def put_org_embedding(
    body: OrgEmbeddingChangeRequest, principal: _OwnerManage, _: _RateLimit, db: _DB
) -> OrgEmbeddingChangeResponse:
    try:
        return await org_embedding.change_embedding(
            db,
            organization_id=_org_id(principal),
            actor_user_id=_user_id(principal),
            body=body,
        )
    except OrgEmbeddingChangeError as exc:
        raise _http_error(exc) from None
