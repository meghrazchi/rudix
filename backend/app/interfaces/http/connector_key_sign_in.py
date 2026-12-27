"""Connect and reconnect a source with a key or token instead of an OAuth sign-in."""

from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Annotated, Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field, SecretStr
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.connectors.services.key_sign_in import KeySignInError, KeySignInService
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine
from app.interfaces.http.connectors import (
    _ADMIN_ROLES,
    ConnectorConnectionResponse,
    _connection_response,
    _ensure_default_sync_job,
    _org_id,
    _require_connector_platform_enabled,
    _setup_service,
    _user_id,
)
from app.models.connector import ConnectorConnection
from app.rate_limit import RateLimitScope, enforce_rate_limit

_STATUS = {
    "provider_not_found": status.HTTP_404_NOT_FOUND,
    "connection_not_found": status.HTTP_404_NOT_FOUND,
    "collection_not_found": status.HTTP_404_NOT_FOUND,
    "source_busy": status.HTTP_429_TOO_MANY_REQUESTS,
    "source_unavailable": status.HTTP_502_BAD_GATEWAY,
}


class SecretBodyRoute(APIRoute):
    """Validation errors without anything that was sent: Pydantic repeats the input, also for
    ``SecretStr``, and a secret typed into the wrong place would be in ``loc``."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                return await original(request)
            except RequestValidationError as exc:
                errors = [_without_input(error) for error in exc.errors()]
            raise RequestValidationError(errors)

        return handler


_FIELDS = frozenset(
    {"connection_id", "provider_key", "display_name", "collection_id", "credentials", "config"}
)


def _without_input(error: dict[str, Any]) -> dict[str, Any]:
    source, *path = error["loc"]
    known = [part for part in path[:1] if part in _FIELDS]
    return {"type": error["type"], "loc": (source, *known), "msg": error["msg"]}


router = APIRouter(
    prefix="/connectors",
    tags=["connectors"],
    route_class=SecretBodyRoute,
    dependencies=[
        Depends(_require_connector_platform_enabled),
        Depends(enforce_rate_limit(RateLimitScope.connector)),
    ],
)
_Admin = Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))]
_Session = Annotated[AsyncSession, Depends(get_db_session)]
_Credentials = Annotated[dict[str, SecretStr], Field(min_length=1, max_length=20)]


class KeyConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    provider_key: str = Field(min_length=1, max_length=64)
    # The fields that ``sign_in`` of the provider names. Never put a key anywhere else.
    credentials: _Credentials
    display_name: str | None = Field(default=None, min_length=1, max_length=255)
    collection_id: UUID | None = None
    # Settings of the provider's ``config_schema``.
    config: dict[str, Any] = Field(default_factory=dict, max_length=50)


class KeyReconnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    credentials: _Credentials


def _key_service() -> KeySignInService:
    return KeySignInService(setup=_setup_service, planner=ConnectorSyncEngine().planner)


def _refused(exc: KeySignInError) -> HTTPException:
    retry = exc.retry_after_seconds
    return HTTPException(
        status_code=_STATUS.get(exc.code, 422),
        detail={"code": exc.code, "message": str(exc)},
        headers={"Retry-After": str(retry)} if retry is not None else None,
    )


async def _finish(
    db_session: AsyncSession, connection: ConnectorConnection, user_id: UUID
) -> ConnectorConnectionResponse:
    """As after an OAuth sign-in: a schedule once nothing is left to choose."""
    ids = {"organization_id": connection.organization_id, "connection_id": connection.id}
    if await _setup_service.is_complete(db_session, **ids):
        await _ensure_default_sync_job(
            db_session, **ids, display_name=connection.display_name, user_id=user_id
        )
    response = _connection_response(connection)
    await db_session.commit()
    return response


@router.post(
    "/key/connect",
    response_model=ConnectorConnectionResponse,
    status_code=status.HTTP_201_CREATED,
)
async def connect_with_key(
    payload: KeyConnectRequest, principal: _Admin, db_session: _Session
) -> ConnectorConnectionResponse:
    """Try the key at the source once, then store it encrypted with a new connection."""
    user_id = _user_id(principal)
    try:
        connection = await _key_service().connect(
            db_session,
            organization_id=_org_id(principal),
            user_id=user_id,
            provider_key=payload.provider_key,
            credentials=payload.credentials,
            config=payload.config,
            display_name=payload.display_name,
            collection_id=payload.collection_id,
        )
    except KeySignInError as exc:
        raise _refused(exc) from exc
    return await _finish(db_session, connection, user_id)


@router.put("/{connection_id}/key", response_model=ConnectorConnectionResponse)
async def reconnect_with_key(
    connection_id: UUID, payload: KeyReconnectRequest, principal: _Admin, db_session: _Session
) -> ConnectorConnectionResponse:
    """Replace the key of a connection; its settings, schedule, and documents stay."""
    user_id = _user_id(principal)
    try:
        connection = await _key_service().reconnect(
            db_session,
            organization_id=_org_id(principal),
            user_id=user_id,
            connection_id=connection_id,
            credentials=payload.credentials,
        )
    except KeySignInError as exc:
        raise _refused(exc) from exc
    return await _finish(db_session, connection, user_id)
