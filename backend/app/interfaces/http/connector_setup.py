"""Finish a connection after signing in: its settings and the list to choose from (C0c)."""

from __future__ import annotations

from typing import Annotated, Any, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.connectors.services.connection_check import ConnectionCheckService
from app.domains.connectors.services.credential_vault import ConnectorCredentialError
from app.domains.connectors.services.oauth_lifecycle import OAuthLifecycleError
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
    ConnectorPermissionError,
    ConnectorProviderUnavailableError,
    ConnectorRateLimitError,
)
from app.domains.connectors.services.setup import ConnectionNotReadyError
from app.domains.connectors.services.setup_schema import SettingsError
from app.domains.connectors.services.sync_engine import ConnectorSyncEngine, SyncEngineError
from app.interfaces.http.connector_sync import start_full_sync
from app.interfaces.http.connectors import (
    _ADMIN_ROLES,
    _org_id,
    _require_connector_platform_enabled,
    _review_service,
    _service,
    _setup_service,
    _user_id,
)
from app.rate_limit import RateLimitScope, enforce_rate_limit

router = APIRouter(
    prefix="/connectors",
    tags=["connectors"],
    dependencies=[
        Depends(_require_connector_platform_enabled),
        Depends(enforce_rate_limit(RateLimitScope.connector)),
    ],
)
_Admin = Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


class SetupFieldResponse(BaseModel):
    name: str
    step: Literal["connect", "choose", "advanced"]
    required: bool
    definition: dict[str, Any]


class ConnectorSetupResponse(BaseModel):
    connection_id: str
    complete: bool
    missing: list[str]
    has_source_list: bool
    # Settings that are a choice too: with one of them, nothing has to be picked from the list.
    source_alternatives: list[str]
    fields: list[SetupFieldResponse]
    values: dict[str, Any]
    # What the admin confirms by saving, and whether that has happened.
    warnings: list[str]
    confirmed: bool


class ConnectorSettingsRequest(BaseModel):
    settings: dict[str, Any] = Field(max_length=50)


class ConnectorSettingsResponse(BaseModel):
    connection_id: str
    complete: bool
    missing: list[str]
    sync_run_id: str | None = None


class SelectableSourceResponse(BaseModel):
    id: str
    name: str
    source_type: str
    parent_id: str | None
    url: str | None
    selectable: bool


class SelectableSourceListResponse(BaseModel):
    items: list[SelectableSourceResponse]
    next_cursor: str | None


class CheckStepResponse(BaseModel):
    name: Literal["sign_in", "list", "read"]
    status: Literal["ok", "failed", "skipped"]
    code: str
    message: str


class ConnectionCheckResponse(BaseModel):
    connection_id: str
    ok: bool
    steps: list[CheckStepResponse]


def _not_ready(exc: Exception) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc))


@router.get("/{connection_id}/setup", response_model=ConnectorSetupResponse)
async def get_connector_setup(
    connection_id: UUID, principal: _Admin, db_session: _Session
) -> ConnectorSetupResponse:
    """What still has to be chosen, the settings with their current values, and their steps."""
    try:
        setup = await _setup_service.setup(
            db_session, organization_id=_org_id(principal), connection_id=connection_id
        )
    except ConnectionNotReadyError as exc:
        raise _not_ready(exc) from exc
    review = await _review_service().get_or_create(
        db_session, organization_id=_org_id(principal), connection_id=connection_id
    )
    warnings = [str(entry["message"]) for entry in review.scope_warnings_json]
    confirmed = review.is_confirmed
    await db_session.commit()
    return ConnectorSetupResponse(
        connection_id=str(connection_id),
        complete=not setup.missing,
        missing=setup.missing,
        has_source_list=setup.has_source_list,
        source_alternatives=list(setup.source_alternatives),
        fields=[
            SetupFieldResponse(
                name=field.name,
                step=field.step,
                required=field.required,
                definition=field.definition,
            )
            for field in setup.fields
        ],
        values=setup.values,
        warnings=warnings,
        confirmed=confirmed,
    )


@router.put("/{connection_id}/setup", response_model=ConnectorSettingsResponse)
async def change_connector_settings(
    connection_id: UUID,
    payload: ConnectorSettingsRequest,
    principal: _Admin,
    db_session: _Session,
) -> ConnectorSettingsResponse:
    """Store settings and, once nothing is missing, start a full sync with them."""
    organization_id, user_id = _org_id(principal), _user_id(principal)
    try:
        missing = await _setup_service.change(
            db_session,
            organization_id=organization_id,
            connection_id=connection_id,
            user_id=user_id,
            settings=payload.settings,
        )
    except ConnectionNotReadyError as exc:
        raise _not_ready(exc) from exc
    except SettingsError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    # Saving this page is the admin's confirmation: it shows the review's warnings.
    await _review_service().confirm(
        db_session, organization_id=organization_id, connection_id=connection_id, user_id=user_id
    )
    await db_session.flush()
    run_id = None
    if missing:
        await db_session.commit()
    else:
        run_id = await _start_sync(db_session, organization_id, connection_id, user_id)
    return ConnectorSettingsResponse(
        connection_id=str(connection_id),
        complete=not missing,
        missing=missing,
        sync_run_id=run_id,
    )


async def _start_sync(
    db_session: AsyncSession, organization_id: UUID, connection_id: UUID, user_id: UUID
) -> str | None:
    """A full pass, because a delta would not see what the new settings add or leave out."""
    try:
        run = await start_full_sync(
            db_session,
            organization_id=organization_id,
            connection_id=connection_id,
            user_id=user_id,
        )
    except SyncEngineError:
        # A sync is running with the old settings: the next scheduled one is a full pass.
        await ConnectorSyncEngine().planner.require_full_pass(
            db_session, organization_id=organization_id, connection_id=connection_id
        )
        await db_session.commit()
        return None
    return str(run.id)


@router.get("/{connection_id}/sources", response_model=SelectableSourceListResponse)
async def list_selectable_sources(
    connection_id: UUID,
    principal: _Admin,
    db_session: _Session,
    query: Annotated[str | None, Query(max_length=200)] = None,
    cursor: Annotated[str | None, Query(max_length=4096)] = None,
    page_size: Annotated[int, Query(ge=1, le=200)] = 50,
) -> SelectableSourceListResponse:
    """Channels, repositories, folders, or projects the signed-in person can choose from."""
    try:
        page = await _setup_service.sources(
            db_session,
            organization_id=_org_id(principal),
            connection_id=connection_id,
            lifecycle=_service(),
            query=query,
            cursor=cursor,
            page_size=page_size,
        )
    except ConnectionNotReadyError as exc:
        raise _not_ready(exc) from exc
    except ConnectorRateLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="the source is busy, try again later",
            headers={"Retry-After": str(max(int(exc.retry_after_seconds), 1))},
        ) from exc
    except (ConnectorAuthError, ConnectorCredentialError, OAuthLifecycleError) as exc:
        await db_session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="sign in to the source again"
        ) from exc
    except (ConnectorPermissionError, ConnectorContentError) as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)[:200]) from exc
    except ConnectorProviderUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY, detail="the source did not answer"
        ) from exc
    return SelectableSourceListResponse(
        items=[
            SelectableSourceResponse(
                id=source.provider_source_id,
                name=source.name,
                source_type=source.source_type,
                parent_id=source.parent_provider_source_id,
                url=source.url,
                selectable=source.metadata.get("selectable", True) is not False,
            )
            for source in page.sources
        ],
        next_cursor=page.next_cursor,
    )


@router.post("/{connection_id}/check", response_model=ConnectionCheckResponse)
async def check_connection(
    connection_id: UUID, principal: _Admin, db_session: _Session
) -> ConnectionCheckResponse:
    """Sign in, list one page, and read one item, without storing any of it."""
    try:
        steps = await ConnectionCheckService(_setup_service).check(
            db_session,
            organization_id=_org_id(principal),
            connection_id=connection_id,
            lifecycle=_service(),
        )
    except ConnectionNotReadyError as exc:
        raise _not_ready(exc) from exc
    return ConnectionCheckResponse(
        connection_id=str(connection_id),
        ok=all(step.status != "failed" for step in steps),
        steps=[
            CheckStepResponse(
                name=step.name, status=step.status, code=step.code, message=step.message
            )
            for step in steps
        ],
    )
