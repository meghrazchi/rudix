"""Role check that also admits scoped API keys (R09-07).

``require_roles`` reads organisation roles, which API-key and service-account principals
do not have (they carry ``api_key_permissions`` instead), so a ``documents:write`` key was
refused by ``POST /documents/upload``. ``require_roles_or_scopes`` keeps the role check for
users and, for credential principals, requires every listed permission to be granted by the
credential's scopes. Routes that use it are part of the public API surface
(``app/api/openapi_surface.py``).

The routes behind it record the acting user (``documents.uploaded_by_user_id``,
``chat_sessions.user_id``, ``audit_logs.user_id``, all foreign keys to ``users``). An API key
acts for the user who created it; a service-account token and an API key whose creator is
gone act for no user, so they are refused with ``403 CREDENTIAL_NOT_LINKED_TO_USER``
instead of failing the insert (``require_user_linked_credential``).

1.0.0 (R10-01) opens the public collection routes to credentials with the scopes
``collections:read`` and ``collections:write``. ``require_permission_or_scopes`` keeps
``require_permission`` for users (custom roles included) and, for credentials, needs the
scope and, on writes, a credential that acts for a user. ``require_scopes_for_credentials``
is for routes that check users only by resource visibility (the collection lists): users pass
unchanged, credentials need the scope.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal, require_permission, require_roles
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session

logger = logging.getLogger(__name__)

CREDENTIAL_SCOPE_DENIED_DETAIL = "API key does not have the required scopes"
CREDENTIAL_NOT_LINKED_TO_USER_DETAIL = (
    "This credential is not linked to a user; use an API key created by an organisation member"
)
SERVICE_ACCOUNT_PROVIDER = "service_account"


def credential_acts_for_user(principal: AuthenticatedPrincipal) -> bool:
    """True for users and for API keys whose ``user_id`` is their creator's ``users.id``.

    Service-account principals carry the account id, and an API key without a creator
    carries its own id (``app/auth/dependencies.py``); neither is a ``users`` row.
    """
    if principal.api_key_permissions is None:
        return True
    if principal.auth_provider == SERVICE_ACCOUNT_PROVIDER:
        return False
    return principal.api_key_id is None or principal.user_id != principal.api_key_id


def _ensure_linked(principal: AuthenticatedPrincipal) -> AuthenticatedPrincipal:
    if credential_acts_for_user(principal):
        return principal
    logger.info(
        "auth.credential_not_linked_to_user",
        extra={
            "auth_provider": principal.auth_provider,
            "organization_id": principal.organization_id,
        },
    )
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=CREDENTIAL_NOT_LINKED_TO_USER_DETAIL,
    )


async def require_user_linked_credential(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
) -> AuthenticatedPrincipal:
    """Refuse credentials that act for no user (see the module docstring)."""
    return _ensure_linked(principal)


def _required_permissions(permissions: Sequence[str]) -> frozenset[str]:
    required = frozenset(p.strip() for p in permissions if p.strip())
    if not required:
        raise ValueError("a scope check needs at least one permission")
    return required


def _ensure_scopes(principal: AuthenticatedPrincipal, required: frozenset[str]) -> None:
    granted = principal.api_key_permissions or frozenset()
    if not required.issubset(granted):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=CREDENTIAL_SCOPE_DENIED_DETAIL,
        )


def require_scopes_for_credentials(
    *permissions: str,
) -> Callable[[AuthenticatedPrincipal], Awaitable[AuthenticatedPrincipal]]:
    """Admit every user unchanged; credentials need scopes granting all ``permissions``."""
    required = _required_permissions(permissions)

    async def dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    ) -> AuthenticatedPrincipal:
        if principal.api_key_permissions is not None:
            _ensure_scopes(principal, required)
        return principal

    return dependency


def require_permission_or_scopes(
    *permissions: str,
    user_linked: bool = False,
) -> Callable[[Request, AuthenticatedPrincipal, AsyncSession], Awaitable[AuthenticatedPrincipal]]:
    """``require_permission`` for users; scopes (and, with ``user_linked``, a user) for keys."""
    required = _required_permissions(permissions)
    user_check = require_permission(*required)

    async def dependency(
        request: Request,
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> AuthenticatedPrincipal:
        if principal.api_key_permissions is None:
            return await user_check(request, principal, db_session)
        _ensure_scopes(principal, required)
        return _ensure_linked(principal) if user_linked else principal

    return dependency


def require_roles_or_scopes(
    roles: Sequence[str],
    permissions: Sequence[str],
) -> Callable[[AuthenticatedPrincipal], Awaitable[AuthenticatedPrincipal]]:
    """Admit users holding one of ``roles`` or user-linked keys granting all ``permissions``."""
    required = frozenset(p.strip() for p in permissions if p.strip())
    if not required:
        raise ValueError("require_roles_or_scopes needs at least one permission")
    role_check = require_roles(*roles)

    async def dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    ) -> AuthenticatedPrincipal:
        if principal.api_key_permissions is not None:
            if not required.issubset(principal.api_key_permissions):
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=CREDENTIAL_SCOPE_DENIED_DETAIL,
                )
            return _ensure_linked(principal)
        return await role_check(principal)

    return dependency
