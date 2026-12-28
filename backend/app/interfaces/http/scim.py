"""SCIM 2.0 Users endpoints, authenticated with the organisation's SCIM bearer token.

0.9.0 (R09-10): the SCIM ``id`` is the Rudix user id (``externalId`` still resolves for links
made before), filters are parsed strictly (``scim_filters``), PATCH follows RFC 7644 forms
(``scim_patch``), every error uses the SCIM error schema (``ScimRoute``), the tenant is bound
after authentication, and deactivation revokes the user's sessions. Discovery endpoints live
in ``scim_discovery.py``.
"""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Header, Request, Response, status
from fastapi.params import Depends
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.metrics_auth import ScimOperation, ScimResult, record_scim_request
from app.db.session import get_db_session
from app.domains.admin.services.audit_service import AuditLogService
from app.domains.scim.schemas.scim import (
    SCIM2Email,
    SCIM2ListResponse,
    SCIM2PatchOp,
    SCIM2UserRequest,
    SCIM2UserResponse,
)
from app.domains.scim.services import scim_notices
from app.domains.scim.services.scim_filters import ScimFilterError, parse_filter
from app.domains.scim.services.scim_patch import (
    ScimPatchError,
    compose_display_name,
    interpret_patch,
)
from app.domains.scim.services.scim_service import (
    MAX_PAGE_SIZE,
    ScimConflict,
    ScimInvalidValue,
    SCIMService,
)
from app.interfaces.http.scim_common import (
    ScimError,
    ScimRoute,
    authenticate_scim,
    scim_json,
)
from app.models.org_scim_config import OrgSCIMConfig
from app.models.user import User

router = APIRouter(prefix="/scim/v2", tags=["scim"], route_class=ScimRoute)

_scim_service = SCIMService()
_audit_service = AuditLogService()


def _user_to_scim(user: User, base_url: str) -> SCIM2UserResponse:
    return SCIM2UserResponse(
        id=str(user.id),
        externalId=user.scim_external_id,
        userName=user.email,
        displayName=user.display_name,
        active=user.is_active,
        emails=[SCIM2Email(value=user.email, primary=True, type="work")],
        meta={
            "resourceType": "User",
            "location": f"{base_url}/Users/{user.id}",
        },
    )


def _scim_base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/") + "/api/v1/scim/v2"


def _user_json(user: User, request: Request, status_code: int = status.HTTP_200_OK) -> JSONResponse:
    return scim_json(_user_to_scim(user, _scim_base_url(request)).model_dump(), status_code)


def _not_found(operation: ScimOperation) -> ScimError:
    record_scim_request(operation, "not_found")
    return ScimError(status.HTTP_404_NOT_FOUND, "User not found.")


def _translate(operation: ScimOperation, exc: Exception) -> ScimError:
    """Service and parser errors to SCIM errors (no exception text from the database)."""
    result: ScimResult = "client_error"
    if isinstance(exc, ScimConflict):
        result = "conflict"
        error = ScimError(status.HTTP_409_CONFLICT, str(exc), scim_type="uniqueness")
    elif isinstance(exc, ScimPatchError):
        error = ScimError(status.HTTP_400_BAD_REQUEST, exc.detail, scim_type=exc.scim_type)  # type: ignore[arg-type]
    elif isinstance(exc, ScimFilterError):
        error = ScimError(status.HTTP_400_BAD_REQUEST, str(exc), scim_type="invalidFilter")
    else:
        error = ScimError(status.HTTP_400_BAD_REQUEST, str(exc), scim_type="invalidValue")
    record_scim_request(operation, result)
    return error


async def _load_user(
    db_session: AsyncSession, config: OrgSCIMConfig, scim_id: str, operation: ScimOperation
) -> User:
    user = await _scim_service.get_user(
        db_session, scim_id=scim_id, organization_id=config.organization_id
    )
    if user is None:
        raise _not_found(operation)
    return user


async def _audit(
    db_session: AsyncSession,
    config: OrgSCIMConfig,
    *,
    action: str,
    user: User,
    metadata: dict[str, Any],
) -> None:
    await _audit_service.record(
        db_session,
        organization_id=config.organization_id,
        user_id=None,
        action=action,
        resource_type="user",
        resource_id=user.id,
        request_id=None,
        metadata=metadata,
    )


def _display_name_from_request(payload: SCIM2UserRequest) -> str | None:
    if payload.displayName is not None:
        return payload.displayName
    if payload.name is None:
        return None
    return payload.name.formatted or (
        " ".join(p for p in (payload.name.givenName, payload.name.familyName) if p) or None
    )


def _email_from_request(payload: SCIM2UserRequest) -> str:
    if payload.emails:
        work = next((e for e in payload.emails if e.type == "work"), None)
        primary = next((e for e in payload.emails if e.primary), None)
        return (work or primary or payload.emails[0]).value
    return payload.userName


# ── Users ─────────────────────────────────────────────────────────────────────


@router.get("/Users")
async def list_users(
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
    startIndex: int = 1,
    count: int = 100,
    filter: str | None = None,
) -> JSONResponse:
    config = await authenticate_scim(authorization, db_session)
    try:
        scim_filter = parse_filter(filter)
    except ScimFilterError as exc:
        raise _translate("list", exc) from exc
    start_index = max(1, startIndex)
    page_size = max(0, min(count, MAX_PAGE_SIZE))

    users, total = await _scim_service.list_users(
        db_session,
        organization_id=config.organization_id,
        start_index=start_index,
        count=page_size,
        scim_filter=scim_filter,
    )
    base_url = _scim_base_url(request)
    resources = [_user_to_scim(u, base_url) for u in users]
    response = SCIM2ListResponse(
        totalResults=total,
        startIndex=start_index,
        itemsPerPage=len(resources),
        Resources=resources,
    )
    record_scim_request("list", "success")
    return scim_json(response.model_dump())


@router.post("/Users", status_code=status.HTTP_201_CREATED)
async def create_user(
    payload: SCIM2UserRequest,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    config = await authenticate_scim(authorization, db_session, method="POST")
    scim_id = payload.externalId or payload.userName
    try:
        user = await _scim_service.provision_user(
            db_session,
            organization_id=config.organization_id,
            scim_external_id=scim_id,
            email=_email_from_request(payload),
            display_name=_display_name_from_request(payload),
            is_active=payload.active,
            config=config,
        )
    except (ScimConflict, ScimInvalidValue) as exc:
        await db_session.rollback()
        raise _translate("create", exc) from exc

    await _audit(
        db_session,
        config,
        action="scim.user.provisioned",
        user=user,
        metadata={"email": user.email, "scim_external_id": scim_id, "severity": "info"},
    )
    await db_session.commit()
    record_scim_request("create", "success")
    return _user_json(user, request, status.HTTP_201_CREATED)


@router.get("/Users/{scim_id}")
async def get_user(
    scim_id: str,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    config = await authenticate_scim(authorization, db_session)
    user = await _load_user(db_session, config, scim_id, "get")
    record_scim_request("get", "success")
    return _user_json(user, request)


@router.put("/Users/{scim_id}")
async def replace_user(
    scim_id: str,
    payload: SCIM2UserRequest,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    config = await authenticate_scim(authorization, db_session, method="PUT")
    user = await _load_user(db_session, config, scim_id, "replace")
    was_active, old_email = user.is_active, user.email
    try:
        user = await _scim_service.update_user(
            db_session,
            user=user,
            display_name=_display_name_from_request(payload),
            is_active=payload.active,
            config=config,
            email=_email_from_request(payload),
            external_id=payload.externalId,
        )
    except (ScimConflict, ScimInvalidValue) as exc:
        await db_session.rollback()
        raise _translate("replace", exc) from exc
    await _audit(
        db_session,
        config,
        action="scim.user.updated",
        user=user,
        metadata={
            "scim_id": scim_id,
            "active": payload.active,
            "sessions_revoked": was_active and not payload.active,
            "severity": "info",
        },
    )
    notices = await scim_notices.queue_update(
        db_session, config, user, was_active=was_active, old_email=old_email
    )
    await db_session.commit()
    await scim_notices.send(db_session, notices)
    record_scim_request("replace", "success")
    return _user_json(user, request)


@router.patch("/Users/{scim_id}")
async def patch_user(
    scim_id: str,
    payload: SCIM2PatchOp,
    request: Request,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> JSONResponse:
    """RFC 7644 PATCH: add, replace, remove on the supported User paths."""
    config = await authenticate_scim(authorization, db_session, method="PATCH")
    user = await _load_user(db_session, config, scim_id, "patch")
    try:
        changes = interpret_patch(payload.Operations)
    except ScimPatchError as exc:
        raise _translate("patch", exc) from exc

    was_active, old_email = user.is_active, user.email
    is_active = changes.active if changes.is_set("active") else user.is_active
    name_changed, display_name = compose_display_name(user.display_name, changes)
    try:
        user = await _scim_service.update_user(
            db_session,
            user=user,
            display_name=display_name,
            is_active=is_active,
            config=config,
            email=changes.email if changes.is_set("email") and changes.email else None,
            external_id=changes.external_id if changes.is_set("external_id") else None,
            set_display_name=name_changed,
        )
    except (ScimConflict, ScimInvalidValue) as exc:
        await db_session.rollback()
        raise _translate("patch", exc) from exc
    if changes.is_set("external_id") and changes.external_id is None:
        user.scim_external_id = None
        await db_session.flush()
    await _audit(
        db_session,
        config,
        action="scim.user.patched",
        user=user,
        metadata={
            "scim_id": scim_id,
            "active": is_active,
            "sessions_revoked": was_active and not is_active,
            "ignored_paths": len(changes.ignored),
            "severity": "info",
        },
    )
    notices = await scim_notices.queue_update(
        db_session, config, user, was_active=was_active, old_email=old_email
    )
    await db_session.commit()
    await scim_notices.send(db_session, notices)
    record_scim_request("patch", "success")
    return _user_json(user, request)


@router.delete("/Users/{scim_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(
    scim_id: str,
    db_session: Annotated[AsyncSession, Depends(get_db_session)],
    authorization: Annotated[str | None, Header()] = None,
) -> Response:
    """SCIM DELETE: deactivates the user, removes the membership, revokes sessions."""
    config = await authenticate_scim(authorization, db_session, method="DELETE")
    user = await _load_user(db_session, config, scim_id, "delete")
    await _scim_service.deprovision_user(db_session, user=user, config=config)
    await _audit(
        db_session,
        config,
        action="scim.user.deprovisioned",
        user=user,
        metadata={
            "scim_id": scim_id,
            "email": user.email,
            "sessions_revoked": True,
            "severity": "warning",
        },
    )
    await scim_notices.queue_removed(db_session, config, user)
    await db_session.commit()
    await scim_notices.send(db_session, None)
    record_scim_request("delete", "success")
    return Response(status_code=status.HTTP_204_NO_CONTENT)


__all__ = ["router"]
