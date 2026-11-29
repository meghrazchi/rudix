"""Dependency for routes that change the identity itself (1.0.0, B2).

See :mod:`app.auth.sso_session_scope`: an SSO session opened by an organisation that is not
the identity's home cannot enrol or remove a second factor, regenerate recovery codes, or
delete the account.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, HTTPException, Request, status

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.auth.principal_snapshot import request_snapshot
from app.auth.sso_session_scope import (
    IDENTITY_MESSAGE,
    SSO_SESSION_SCOPE,
    is_foreign_identity_session,
    refuse,
)
from app.core.config import settings


async def require_identity_authority(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
) -> None:
    """FastAPI dependency for routes that change the identity itself (MFA, account deletion)."""
    if not settings.sso_restrict_foreign_identity_sessions:
        return
    snapshot = request_snapshot(request, user_id=principal.user_id)
    if snapshot is None or not is_foreign_identity_session(snapshot):
        return
    refuse("identity", snapshot, path=str(request.scope.get("path") or ""))
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={"code": SSO_SESSION_SCOPE, "message": IDENTITY_MESSAGE},
    )


__all__ = ["require_identity_authority"]
