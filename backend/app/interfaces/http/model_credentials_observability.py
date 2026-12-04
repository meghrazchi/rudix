"""``/model-credentials/observability``: an organization's own Langfuse project (R11-10).

Owner only, like the model keys (``model_credentials:view`` / ``:manage`` plus the ``owner``
membership role; API keys and service accounts are refused), and only while
``LANGFUSE_ORG_PROJECTS_ENABLED`` is on (else ``404``). The Langfuse keys are write-only.

- GET    ``/model-credentials/observability``  host, last four of the public key, settings,
  and the effective settings after the platform floor
- PUT    ``/model-credentials/observability``  set or replace (host allowlisted)
- DELETE ``/model-credentials/observability``  remove

``PUT`` and ``DELETE`` share the key-change rate limit (``RATE_LIMIT_MODEL_CREDENTIAL_REQUESTS``)
and need a fresh re-authentication. Registered before ``/model-credentials`` so
``observability`` is never read as a provider name.
"""

from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.admin import model_observability as workflow
from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.auth.recent_auth import require_recent_auth
from app.core.config import settings
from app.db.session import get_db_session
from app.domains.model_provider.schemas.credentials import ModelCredentialErrorResponse
from app.domains.model_provider.schemas.observability import (
    ObservabilitySettingsRequest,
    ObservabilitySettingsResponse,
)
from app.domains.model_provider.services.credential_service import CredentialRequestError
from app.models.permissions import PermissionType
from app.rate_limit import RateLimitScope, enforce_rate_limit
from app.rate_limit.org_action import enforce_org_action_limit

router = APIRouter(prefix="/model-credentials/observability", tags=["model-credentials"])

_OwnerView = Annotated[
    AuthenticatedPrincipal,
    Depends(require_owner_permission(PermissionType.model_credentials_view.value)),
]
_OwnerManage = Annotated[
    AuthenticatedPrincipal,
    Depends(require_owner_permission(PermissionType.model_credentials_manage.value)),
]
_AdminRateLimit = Annotated[None, Depends(enforce_rate_limit(RateLimitScope.admin))]
_DB = Annotated[AsyncSession, Depends(get_db_session)]
_RESPONSES: dict[int | str, dict[str, object]] = {
    status.HTTP_403_FORBIDDEN: {
        "model": ModelCredentialErrorResponse,
        "description": "Not an owner, or re-authentication or step-up needed.",
    },
    # Explicit descriptions keep the exported schema independent of the Python version's
    # HTTP phrases (see model_credentials._RESPONSES).
    status.HTTP_404_NOT_FOUND: {
        "model": ModelCredentialErrorResponse,
        "description": "`not_found`: no Langfuse project is configured.",
    },
    status.HTTP_409_CONFLICT: {
        "model": ModelCredentialErrorResponse,
        "description": "A concurrent change for the organization; retry.",
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ModelCredentialErrorResponse,
        "description": "`host_not_allowed`, or a request validation error.",
    },
    status.HTTP_429_TOO_MANY_REQUESTS: {
        "model": ModelCredentialErrorResponse,
        "description": "`rate_limit_exceeded`: too many requests.",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ModelCredentialErrorResponse,
        "description": "`encryption_unavailable`: Langfuse keys cannot be stored right now.",
    },
}
_MESSAGES = {
    "not_found": "No Langfuse project is configured here.",
    "host_not_allowed": "The Langfuse host is not an allowed host.",
    "encryption_unavailable": "Langfuse keys cannot be stored right now.",
    "conflict": "The Langfuse project was changed at the same time. Try again.",
}


def _org_id(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.organization_id))
    except ValueError:
        raise HTTPException(status_code=403, detail="Invalid organization context") from None


def _user_id(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(str(principal.user_id))
    except ValueError:
        return None


def _request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) else None


def _raise(exc: CredentialRequestError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status_code, detail={"code": exc.code, "message": _MESSAGES[exc.code]}
    ) from None


async def _change_limit(principal: _OwnerManage) -> None:
    await enforce_org_action_limit(
        action="model_credentials.write",
        organization_id=str(_org_id(principal)),
        limit=settings.rate_limit_model_credential_requests,
    )


_ChangeLimit = Annotated[None, Depends(_change_limit)]
# Parameters, not route ``dependencies``: the owner check and the rate limit run first.
_ReauthSet = Annotated[None, Depends(require_recent_auth("model_observability.set"))]
_ReauthRemove = Annotated[None, Depends(require_recent_auth("model_observability.remove"))]


@router.get("", response_model=ObservabilitySettingsResponse, responses=_RESPONSES)
async def get_observability_settings(
    principal: _OwnerView, _: _AdminRateLimit, db: _DB
) -> ObservabilitySettingsResponse:
    try:
        return await workflow.get_settings(db, organization_id=_org_id(principal))
    except CredentialRequestError as exc:
        _raise(exc)


@router.put("", response_model=ObservabilitySettingsResponse, responses=_RESPONSES)
async def set_observability_settings(
    body: ObservabilitySettingsRequest,
    request: Request,
    principal: _OwnerManage,
    _: _ChangeLimit,
    __: _ReauthSet,
    db: _DB,
) -> ObservabilitySettingsResponse:
    try:
        return await workflow.set_settings(
            db,
            organization_id=_org_id(principal),
            body=body,
            actor_user_id=_user_id(principal),
            request_id=_request_id(request),
        )
    except CredentialRequestError as exc:
        await db.rollback()
        _raise(exc)


@router.delete(
    "",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=_RESPONSES,
)
async def remove_observability_settings(
    request: Request,
    principal: _OwnerManage,
    _: _ChangeLimit,
    __: _ReauthRemove,
    db: _DB,
) -> Response:
    try:
        await workflow.remove_settings(
            db,
            organization_id=_org_id(principal),
            actor_user_id=_user_id(principal),
            request_id=_request_id(request),
        )
    except CredentialRequestError as exc:
        await db.rollback()
        _raise(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
