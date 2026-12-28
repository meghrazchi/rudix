"""Shared SCIM 2.0 HTTP plumbing: error bodies, router-level error handling, token auth.

Every SCIM answer that is not a success uses the RFC 7644 error schema
(``urn:ietf:params:scim:api:messages:2.0:Error``) with ``application/scim+json`` (0.9.0,
R09-10). :class:`ScimRoute` is the router's route class: it turns :class:`ScimError`,
FastAPI ``HTTPException`` (including the ``401`` raised by authentication), and request
validation errors into that body, so no SCIM route answers in the app's generic format.
"""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.logging import get_logger
from app.core.metrics_auth import record_scim_request
from app.db.tenant_context import bind_resolved_tenant
from app.domains.portability.services import org_lifecycle
from app.domains.scim.schemas.scim import SCIM2ErrorResponse, ScimType
from app.domains.scim.services.scim_service import SCIMService
from app.models.org_scim_config import OrgSCIMConfig

SCIM_CONTENT_TYPE = "application/scim+json"
_scim_service = SCIMService()
_logger = get_logger("events.scim")


class ScimError(Exception):
    """An error answered with the SCIM error schema."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        *,
        scim_type: ScimType | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.scim_type: ScimType | None = scim_type
        self.headers = headers


def scim_error_response(
    status_code: int,
    detail: str,
    *,
    scim_type: ScimType | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body = SCIM2ErrorResponse(status=str(status_code), detail=detail, scimType=scim_type)
    return JSONResponse(
        status_code=status_code,
        content=body.model_dump(exclude_none=True),
        media_type=SCIM_CONTENT_TYPE,
        headers=headers,
    )


def scim_json(content: Any, status_code: int = status.HTTP_200_OK) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=content, media_type=SCIM_CONTENT_TYPE)


def _http_detail(exc: StarletteHTTPException) -> str:
    detail = exc.detail
    if isinstance(detail, str) and detail:
        return detail
    if isinstance(detail, dict) and isinstance(detail.get("message"), str):
        return str(detail["message"])
    return "Request failed."


class ScimRoute(APIRoute):
    """Route class that answers every error of a SCIM route in the SCIM error schema."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except ScimError as exc:
                return scim_error_response(
                    exc.status_code, exc.detail, scim_type=exc.scim_type, headers=exc.headers
                )
            except RequestValidationError:
                return scim_error_response(
                    status.HTTP_400_BAD_REQUEST,
                    "The request body is not a valid SCIM resource.",
                    scim_type="invalidSyntax",
                )
            except StarletteHTTPException as exc:
                return scim_error_response(
                    exc.status_code, _http_detail(exc), headers=dict(exc.headers or {}) or None
                )

        return handler


async def authenticate_scim(
    authorization: str | None, db_session: AsyncSession, *, method: str = "GET"
) -> OrgSCIMConfig:
    """Resolve the SCIM token's configuration and bind its organisation as the tenant.

    The tenant is bound before any read of users or write of audit rows, so strict row-level
    security applies to the token's organisation only.
    """
    token_hash = _scim_service.authenticate_scim_request(authorization)
    config = (
        None
        if token_hash is None
        else await _scim_service.get_config_by_token_hash(db_session, token_hash=token_hash)
    )
    if config is None:
        record_scim_request("auth", "unauthorized")
        _logger.warning("scim.auth.failed", reason="missing" if token_hash is None else "invalid")
        raise ScimError(
            status.HTTP_401_UNAUTHORIZED,
            "Missing, invalid, or revoked SCIM bearer token.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    await bind_resolved_tenant(db_session, config.organization_id, path="scim")
    if method.upper() not in org_lifecycle.SAFE_METHODS:
        state = await org_lifecycle.get_state(db_session, config.organization_id)
        if state is not None and state != org_lifecycle.State.active:
            # Provisioning changes members; refuse while read-only or importing (R17-03).
            raise ScimError(
                status.HTTP_403_FORBIDDEN
                if state == org_lifecycle.State.read_only
                else status.HTTP_409_CONFLICT,
                "This organization is read-only or being imported. Provisioning is paused.",
            )
    return config


__all__ = [
    "SCIM_CONTENT_TYPE",
    "ScimError",
    "ScimRoute",
    "authenticate_scim",
    "scim_error_response",
    "scim_json",
]
