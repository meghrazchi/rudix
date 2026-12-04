"""``/model-credentials``: an organization's own model provider keys (1.1.0, R11-09).

Owner only (``model_credentials:view`` / ``:manage`` plus the ``owner`` membership role; API
keys and service accounts are refused), and only while organization keys are on (else
``404``). The key is write-only: no response carries it.

- GET    ``/model-credentials``                  list (provider, label, last4, status, times)
- PUT    ``/model-credentials/{provider}``       set or rotate; verified before it is stored
- POST   ``/model-credentials/{provider}/verify`` re-verify the stored key
- DELETE ``/model-credentials/{provider}``       revoke; clients built from it are dropped
- GET    ``/model-credentials/events``           history, paginated
- PATCH  ``/model-credentials/policy``           ``own_keys_only``

``PUT`` and ``verify`` share a per-organization rate limit
(``RATE_LIMIT_MODEL_CREDENTIAL_REQUESTS``); ``PUT`` and ``DELETE`` need a fresh
re-authentication (``require_recent_auth``: MFA step-up, else ``X-Rudix-Reauth``).
"""

from __future__ import annotations

from typing import Annotated, NoReturn
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.application.admin import model_credentials as workflow
from app.auth.models import AuthenticatedPrincipal
from app.auth.owner_permissions import require_owner_permission
from app.auth.recent_auth import require_recent_auth
from app.core.config import settings
from app.db.session import get_db_session
from app.domains.model_provider.schemas.credentials import (
    CredentialProvider,
    ModelCredentialErrorResponse,
    ModelCredentialEventsResponse,
    ModelCredentialListResponse,
    ModelCredentialPolicyRequest,
    ModelCredentialPolicyResponse,
    ModelCredentialSetRequest,
    ModelCredentialSetResponse,
    ModelCredentialVerifyResponse,
)
from app.domains.model_provider.services.credential_service import CredentialRequestError
from app.models.permissions import PermissionType
from app.rate_limit import RateLimitScope, enforce_rate_limit
from app.rate_limit.org_action import enforce_org_action_limit

router = APIRouter(prefix="/model-credentials", tags=["model-credentials"])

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
        "description": "Not an owner, or re-authentication or step-up needed "
        "(`reauth_required`, `step_up_required`, ...).",
    },
    # Every entry names its description: without one FastAPI falls back to the Python
    # version's HTTP phrase (422 changed in 3.13), and the exported schema would differ.
    status.HTTP_404_NOT_FOUND: {
        "model": ModelCredentialErrorResponse,
        "description": "`not_found`: no model key is configured for the provider.",
    },
    status.HTTP_409_CONFLICT: {
        "model": ModelCredentialErrorResponse,
        "description": "`conflict`: another change to this key is in progress; retry.",
    },
    status.HTTP_422_UNPROCESSABLE_ENTITY: {
        "model": ModelCredentialErrorResponse,
        "description": "`base_url_not_allowed`, `verification_failed` (with a `reason`), "
        "or a request validation error.",
    },
    status.HTTP_429_TOO_MANY_REQUESTS: {
        "model": ModelCredentialErrorResponse,
        "description": "`rate_limit_exceeded`: too many key changes or verifications.",
    },
    status.HTTP_503_SERVICE_UNAVAILABLE: {
        "model": ModelCredentialErrorResponse,
        "description": "`encryption_unavailable`: model keys cannot be stored right now.",
    },
}
_MESSAGES = {
    "not_found": "No model key is configured here.",
    "verification_failed": "The provider did not accept the key.",
    "base_url_not_allowed": "The base URL is not an allowed provider host.",
    "encryption_unavailable": "Model keys cannot be stored right now.",
    "conflict": "Another change to this key is in progress. Try again.",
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
    detail: dict[str, object] = {"code": exc.code, "message": _MESSAGES[exc.code]}
    if exc.reason is not None:
        detail["reason"] = exc.reason
    raise HTTPException(status_code=exc.status_code, detail=detail) from None


async def _key_change_limit(principal: _OwnerManage) -> None:
    await enforce_org_action_limit(
        action="model_credentials.write",
        organization_id=str(_org_id(principal)),
        limit=settings.rate_limit_model_credential_requests,
    )


_KeyChangeLimit = Annotated[None, Depends(_key_change_limit)]
# Parameters, not route ``dependencies``: the owner check and the rate limit run first, so
# a refused caller never consumes a re-authentication token.
_ReauthSet = Annotated[None, Depends(require_recent_auth("model_credential.set"))]
_ReauthRevoke = Annotated[None, Depends(require_recent_auth("model_credential.revoke"))]


@router.get("", response_model=ModelCredentialListResponse, responses=_RESPONSES)
async def list_model_credentials(
    principal: _OwnerView, _: _AdminRateLimit, db: _DB
) -> ModelCredentialListResponse:
    try:
        return await workflow.list_keys(db, organization_id=_org_id(principal))
    except CredentialRequestError as exc:
        _raise(exc)


@router.get("/events", response_model=ModelCredentialEventsResponse, responses=_RESPONSES)
async def list_model_credential_events(
    principal: _OwnerView,
    _: _AdminRateLimit,
    db: _DB,
    provider: CredentialProvider | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0, le=10_000)] = 0,
) -> ModelCredentialEventsResponse:
    try:
        return await workflow.list_events(
            db, organization_id=_org_id(principal), provider=provider, limit=limit, offset=offset
        )
    except CredentialRequestError as exc:
        _raise(exc)


@router.patch("/policy", response_model=ModelCredentialPolicyResponse, responses=_RESPONSES)
async def update_model_credential_policy(
    body: ModelCredentialPolicyRequest,
    request: Request,
    principal: _OwnerManage,
    _: _AdminRateLimit,
    db: _DB,
) -> ModelCredentialPolicyResponse:
    try:
        return await workflow.set_policy(
            db,
            organization_id=_org_id(principal),
            own_keys_only=body.own_keys_only,
            actor_user_id=_user_id(principal),
            request_id=_request_id(request),
        )
    except CredentialRequestError as exc:
        _raise(exc)


@router.put(
    "/{provider}",
    response_model=ModelCredentialSetResponse,
    responses=_RESPONSES,
)
async def set_model_credential(
    provider: CredentialProvider,
    body: ModelCredentialSetRequest,
    request: Request,
    principal: _OwnerManage,
    _: _KeyChangeLimit,
    __: _ReauthSet,
    db: _DB,
) -> ModelCredentialSetResponse:
    try:
        return await workflow.set_key(
            db,
            organization_id=_org_id(principal),
            provider=provider,
            body=body,
            actor_user_id=_user_id(principal),
            request_id=_request_id(request),
        )
    except CredentialRequestError as exc:
        _raise(exc)


@router.post(
    "/{provider}/verify", response_model=ModelCredentialVerifyResponse, responses=_RESPONSES
)
async def verify_model_credential(
    provider: CredentialProvider,
    request: Request,
    principal: _OwnerManage,
    _: _KeyChangeLimit,
    db: _DB,
) -> ModelCredentialVerifyResponse:
    try:
        return await workflow.verify_key(
            db,
            organization_id=_org_id(principal),
            provider=provider,
            actor_user_id=_user_id(principal),
            request_id=_request_id(request),
        )
    except CredentialRequestError as exc:
        _raise(exc)


@router.delete(
    "/{provider}",
    status_code=status.HTTP_204_NO_CONTENT,
    response_class=Response,
    responses=_RESPONSES,
)
async def revoke_model_credential(
    provider: CredentialProvider,
    request: Request,
    principal: _OwnerManage,
    _: _AdminRateLimit,
    __: _ReauthRevoke,
    db: _DB,
) -> Response:
    try:
        await workflow.revoke_key(
            db,
            organization_id=_org_id(principal),
            provider=provider,
            actor_user_id=_user_id(principal),
            request_id=_request_id(request),
        )
    except CredentialRequestError as exc:
        _raise(exc)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
