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
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated

from fastapi import Depends, HTTPException, status

from app.auth.dependencies import get_current_principal, require_roles
from app.auth.models import AuthenticatedPrincipal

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
