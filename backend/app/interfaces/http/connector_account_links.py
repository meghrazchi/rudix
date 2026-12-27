"""A member's own accounts at connected sources: list, link by signing in, remove.

Every answer is about the caller only. That somebody else uses an account is said without who.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.credential_scopes import SERVICE_ACCOUNT_PROVIDER
from app.auth.dependencies import require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.domains.connectors.services.account_link import AccountLinkService, MaySee
from app.domains.connectors.services.account_link_sign_in import AccountLinkError
from app.interfaces.http.connectors import (
    _ADMIN_ROLES,
    _ALL_MEMBER_ROLES,
    _org_id,
    _require_connector_platform_enabled,
    _service,
    _setup_service,
    _user_id,
    _visible_connection_ids,
)
from app.models.connector import ConnectorConnection
from app.rate_limit import RateLimitScope, enforce_rate_limit

_STATUS = {
    "connection_not_found": status.HTTP_404_NOT_FOUND,
    "invalid_state": status.HTTP_400_BAD_REQUEST,
    "sign_in_cancelled": status.HTTP_400_BAD_REQUEST,
    "sign_in_failed": status.HTTP_400_BAD_REQUEST,
    "source_busy": status.HTTP_429_TOO_MANY_REQUESTS,
    "source_unavailable": status.HTTP_502_BAD_GATEWAY,
}

router = APIRouter(
    prefix="/connectors",
    tags=["connectors"],
    dependencies=[
        Depends(_require_connector_platform_enabled),
        Depends(enforce_rate_limit(RateLimitScope.connector)),
    ],
)


def _person(
    principal: Annotated[AuthenticatedPrincipal, Depends(require_roles(*_ALL_MEMBER_ROLES))],
) -> AuthenticatedPrincipal:
    """A link stands for a person who signed in, so an API key can neither make nor see one."""
    if principal.api_key_id is not None or principal.auth_provider == SERVICE_ACCOUNT_PROVIDER:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="A personal sign-in is needed."
        )
    return principal


_Member = Annotated[AuthenticatedPrincipal, Depends(_person)]
_Session = Annotated[AsyncSession, Depends(get_db_session)]


class LinkableSourceResponse(BaseModel):
    connection_id: str
    display_name: str
    provider_key: str
    provider_name: str
    linked_at: datetime | None
    matched_by_email: bool = Field(
        description="The source knows the caller by their address; there is nothing to link."
    )
    can_link: bool


class LinkableSourceListResponse(BaseModel):
    items: list[LinkableSourceResponse]
    sees_everything: bool = Field(
        description="Owners and admins read every synced document, with or without a link."
    )


class AccountLinkStartResponse(BaseModel):
    authorization_url: str
    expires_at: datetime


class AccountLinkCompleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    state: str = Field(min_length=1, max_length=256)
    # Missing when the person did not finish the sign-in.
    code: str | None = Field(default=None, max_length=4096)


class AccountLinkCompleteResponse(BaseModel):
    connection_id: str


def _links() -> AccountLinkService:
    return AccountLinkService(setup=_setup_service, lifecycle=_service())


def _is_admin(principal: AuthenticatedPrincipal) -> bool:
    return not set(principal.roles).isdisjoint(_ADMIN_ROLES)


def _may_see(principal: AuthenticatedPrincipal, session: AsyncSession) -> MaySee:
    async def visible(connections: Sequence[ConnectorConnection]) -> set[UUID]:
        return await _visible_connection_ids(principal, session, connections)

    return visible


def _refused(exc: AccountLinkError) -> HTTPException:
    retry = exc.retry_after_seconds
    return HTTPException(
        status_code=_STATUS.get(exc.code, status.HTTP_409_CONFLICT),
        detail={"code": exc.code, "message": str(exc)},
        headers={"Retry-After": str(retry)} if retry is not None else None,
    )


@router.get("/account-links", response_model=LinkableSourceListResponse)
async def list_account_links(
    principal: _Member, db_session: _Session
) -> LinkableSourceListResponse:
    """The connected sources where the caller linked their own account, or can."""
    is_admin = _is_admin(principal)
    sources = await _links().sources(
        db_session,
        organization_id=_org_id(principal),
        user_id=_user_id(principal),
        is_admin=is_admin,
        may_see=_may_see(principal, db_session),
    )
    return LinkableSourceListResponse(
        items=[
            LinkableSourceResponse(
                connection_id=str(source.connection_id),
                display_name=source.display_name,
                provider_key=source.provider_key,
                provider_name=source.provider_name,
                linked_at=source.linked_at,
                matched_by_email=source.matched_by_address,
                can_link=source.can_link,
            )
            for source in sources
        ],
        sees_everything=is_admin,
    )


@router.post("/account-links/complete", response_model=AccountLinkCompleteResponse)
async def complete_account_link(
    payload: AccountLinkCompleteRequest, principal: _Member, db_session: _Session
) -> AccountLinkCompleteResponse:
    """Finish a sign-in that the same person started a few minutes ago."""
    try:
        connection_id = await _links().complete(
            db_session,
            organization_id=_org_id(principal),
            user_id=_user_id(principal),
            state=payload.state,
            code=payload.code,
        )
    except AccountLinkError as exc:
        raise _refused(exc) from exc
    return AccountLinkCompleteResponse(connection_id=str(connection_id))


@router.post("/{connection_id}/account-link", response_model=AccountLinkStartResponse)
async def start_account_link(
    connection_id: UUID, principal: _Member, db_session: _Session
) -> AccountLinkStartResponse:
    """The address of the provider where the caller signs in with their own account."""
    try:
        started = await _links().start(
            db_session,
            organization_id=_org_id(principal),
            connection_id=connection_id,
            user_id=_user_id(principal),
            is_admin=_is_admin(principal),
            may_see=_may_see(principal, db_session),
        )
    except AccountLinkError as exc:
        raise _refused(exc) from exc
    return AccountLinkStartResponse(
        authorization_url=started.authorization_url, expires_at=started.expires_at
    )


@router.delete("/{connection_id}/account-link", status_code=status.HTTP_204_NO_CONTENT)
async def remove_account_link(
    connection_id: UUID, principal: _Member, db_session: _Session
) -> None:
    """Forget the caller's account; what it opened is closed with the next request."""
    try:
        await _links().remove(
            db_session,
            organization_id=_org_id(principal),
            connection_id=connection_id,
            user_id=_user_id(principal),
        )
    except AccountLinkError as exc:
        raise _refused(exc) from exc
