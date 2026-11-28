"""Admin routes for bot channel scopes, usage, and disconnect (R09-04, anchor v090-C1).

Kept apart from ``bots.py`` so that module does not keep growing. Owner/admin only.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, date, datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.core.logging import get_logger
from app.db.session import get_db_session
from app.domains.bots.schemas.bots import (
    BotChannelScopesResponse,
    BotInstallationConfig,
    BotInstallationResponse,
    BotUsageDay,
    BotUsageResponse,
)
from app.domains.bots.services.channel_scopes import (
    ChannelScopeValidationError,
    merge_installation_config,
    parse_installation_config,
    validate_scope_targets,
)
from app.interfaces.http.bots import (
    _ADMIN_ROLES,
    _audit_service,
    _credential_vault,
    _installation_response,
    _organization_id,
    _repository,
    _request_id,
    _require_installation,
    _user_id,
)

router = APIRouter(prefix="/admin/bots", tags=["bots"])
logger = get_logger("bots.admin_scopes")

_AdminPrincipal = Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ADMIN_ROLES))]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


def scope_validation_http_error(exc: ChannelScopeValidationError) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail={"code": exc.code, "message": exc.message, "ids": exc.ids},
    )


@router.get(
    "/installations/{installation_id}/channel-scopes",
    response_model=BotChannelScopesResponse,
)
async def get_bot_channel_scopes(
    installation_id: str,
    principal: _AdminPrincipal,
    db_session: _Session,
) -> BotChannelScopesResponse:
    installation = await _require_installation(
        db_session,
        installation_id=installation_id,
        organization_id=_organization_id(principal),
    )
    return BotChannelScopesResponse(
        installation_id=str(installation.id),
        config=parse_installation_config(installation.config_json),
    )


@router.put(
    "/installations/{installation_id}/channel-scopes",
    response_model=BotChannelScopesResponse,
)
async def put_bot_channel_scopes(
    request: Request,
    installation_id: str,
    payload: BotInstallationConfig,
    principal: _AdminPrincipal,
    db_session: _Session,
) -> BotChannelScopesResponse:
    organization_id = _organization_id(principal)
    installation = await _require_installation(
        db_session,
        installation_id=installation_id,
        organization_id=organization_id,
    )
    try:
        await validate_scope_targets(db_session, organization_id=organization_id, config=payload)
    except ChannelScopeValidationError as exc:
        raise scope_validation_http_error(exc) from exc
    installation = await _repository.update_installation(
        db_session,
        installation=installation,
        config=merge_installation_config(installation.config_json, payload),
    )
    await _audit_service.record(
        db_session,
        organization_id=organization_id,
        user_id=_user_id(principal),
        action="bots.channel_scopes.updated",
        resource_type="bot_installation",
        resource_id=installation.id,
        request_id=_request_id(request),
        metadata={
            "provider": installation.provider,
            "channel_count": len(payload.channel_scopes),
            "allowed_scope_modes": list(payload.allowed_scope_modes),
            "require_channel_mapping": payload.require_channel_mapping,
        },
    )
    await db_session.commit()
    await db_session.refresh(installation)
    logger.info(
        "bots.channel_scopes.updated",
        organization_id=str(organization_id),
        installation_id=str(installation.id),
        channel_count=len(payload.channel_scopes),
    )
    return BotChannelScopesResponse(
        installation_id=str(installation.id),
        config=parse_installation_config(installation.config_json),
    )


def _build_usage_days(
    rows: list[tuple[date, str, int]],
) -> tuple[list[BotUsageDay], dict[str, int]]:
    per_day: dict[date, dict[str, int]] = defaultdict(dict)
    totals: dict[str, int] = defaultdict(int)
    for day, action, count in rows:
        outcome = action.removeprefix("bots.ask.")
        per_day[day][outcome] = per_day[day].get(outcome, 0) + count
        totals[outcome] += count
    daily = [
        BotUsageDay(day=day, outcomes=outcomes, total=sum(outcomes.values()))
        for day, outcomes in sorted(per_day.items())
    ]
    return daily, dict(totals)


@router.get(
    "/installations/{installation_id}/usage",
    response_model=BotUsageResponse,
)
async def get_bot_usage(
    installation_id: str,
    principal: _AdminPrincipal,
    db_session: _Session,
    days: Annotated[int, Query(ge=1, le=90)] = 30,
) -> BotUsageResponse:
    organization_id = _organization_id(principal)
    installation = await _require_installation(
        db_session,
        installation_id=installation_id,
        organization_id=organization_id,
    )
    since = datetime.now(UTC) - timedelta(days=days)
    rows = await _repository.usage_counts_by_day(
        db_session,
        organization_id=organization_id,
        installation_id=installation.id,
        since=since,
    )
    distinct_users, last_activity = await _repository.usage_summary(
        db_session,
        organization_id=organization_id,
        installation_id=installation.id,
        since=since,
    )
    daily, totals = _build_usage_days(rows)
    return BotUsageResponse(
        installation_id=str(installation.id),
        days=days,
        since=since,
        totals=totals,
        total_requests=totals.get("requested", 0),
        distinct_users=distinct_users,
        last_activity_at=last_activity,
        daily=daily,
    )


@router.post(
    "/installations/{installation_id}/disconnect",
    response_model=BotInstallationResponse,
)
async def disconnect_bot_installation(
    request: Request,
    installation_id: str,
    principal: _AdminPrincipal,
    db_session: _Session,
) -> BotInstallationResponse:
    organization_id = _organization_id(principal)
    installation = await _require_installation(
        db_session,
        installation_id=installation_id,
        organization_id=organization_id,
    )
    installation = await _repository.update_installation(
        db_session, installation=installation, status="disabled"
    )
    installation = await _credential_vault.clear_bot_token(db_session, installation=installation)
    await _audit_service.record(
        db_session,
        organization_id=organization_id,
        user_id=_user_id(principal),
        action="bots.installation.disconnected",
        resource_type="bot_installation",
        resource_id=installation.id,
        request_id=_request_id(request),
        metadata={
            "provider": installation.provider,
            "external_workspace_id": installation.external_workspace_id,
        },
    )
    await db_session.commit()
    await db_session.refresh(installation)
    logger.info(
        "bots.installation.disconnected",
        organization_id=str(organization_id),
        installation_id=str(installation.id),
        provider=installation.provider,
    )
    return _installation_response(installation)
