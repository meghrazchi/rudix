"""Role check that also admits scoped API keys and service-account tokens (R09-07).

``require_roles`` reads organisation roles, which API-key and service-account principals
do not have (they carry ``api_key_permissions`` instead), so a ``documents:write`` key was
refused by ``POST /documents/upload``. ``require_roles_or_scopes`` keeps the role check for
users and, for credential principals, requires every listed permission to be granted by the
credential's scopes. Routes that use it are part of the public API surface
(``app/api/openapi_surface.py``).
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import Annotated

from fastapi import Depends, HTTPException, status

from app.auth.dependencies import get_current_principal, require_roles
from app.auth.models import AuthenticatedPrincipal

CREDENTIAL_SCOPE_DENIED_DETAIL = "API key does not have the required scopes"


def require_roles_or_scopes(
    roles: Sequence[str],
    permissions: Sequence[str],
) -> Callable[[AuthenticatedPrincipal], Awaitable[AuthenticatedPrincipal]]:
    """Admit users holding one of ``roles`` or credentials granting all ``permissions``."""
    required = frozenset(p.strip() for p in permissions if p.strip())
    if not required:
        raise ValueError("require_roles_or_scopes needs at least one permission")
    role_check = require_roles(*roles)

    async def dependency(
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    ) -> AuthenticatedPrincipal:
        if principal.api_key_permissions is not None:
            if required.issubset(principal.api_key_permissions):
                return principal
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=CREDENTIAL_SCOPE_DENIED_DETAIL,
            )
        return await role_check(principal)

    return dependency
