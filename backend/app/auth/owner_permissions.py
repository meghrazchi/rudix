"""Owner-only permission dependency (R11-03).

``model_credentials:*`` permissions belong to the built-in ``owner`` role alone. The check
is two-layered: the permission must resolve for the caller and the membership role must be
``owner`` (defence in depth against a mis-granted permission). API keys and service
accounts are always refused.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal, require_permission
from app.auth.models import AuthenticatedPrincipal
from app.db.session import get_db_session
from app.models.enums import OrganizationRole

_DETAIL = "This operation is restricted to the organization owner"


def require_owner_permission(
    permission: str,
) -> Callable[[Request, AuthenticatedPrincipal, AsyncSession], Awaitable[AuthenticatedPrincipal]]:
    """Dependency admitting only an ``owner`` member who holds ``permission``."""
    permission_check = require_permission(permission)

    async def dependency(
        request: Request,
        principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
        db_session: Annotated[AsyncSession, Depends(get_db_session)],
    ) -> AuthenticatedPrincipal:
        # Credentials carry scopes, never owner-only permissions.
        if principal.api_key_permissions is not None or principal.api_key_id is not None:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_DETAIL)
        if OrganizationRole.owner.value not in principal.roles:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=_DETAIL)
        return await permission_check(request, principal, db_session)

    return dependency
