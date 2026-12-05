"""Who may put a privileged scope on a new API key or service account.

Creating a credential needs ``api_keys:create`` or ``service_accounts:create``, which roles such
as ``developer`` hold. Most scopes only need to be valid. A privileged scope also needs its
permission on the creator, so nobody can mint a credential that is stronger than they are:
``evaluations:manage`` needs ``evaluations:manage`` (owners and admins, or a custom role with it).

``quality_gates:run`` and ``documents:write`` are not checked here yet; see
``docs/11_SECURITY_AND_PRODUCTION_CHECKLIST.md`` (known follow-up).
"""

from __future__ import annotations

from collections.abc import Iterable

from fastapi import HTTPException, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import require_permission
from app.auth.models import AuthenticatedPrincipal
from app.models.permissions import PermissionType

# Scope -> permission the creator must hold to grant it.
PRIVILEGED_SCOPE_PERMISSIONS: dict[str, str] = {
    "evaluations:manage": PermissionType.evaluations_manage.value,
}

SCOPE_GRANT_DENIED_DETAIL = "You cannot grant a scope with permissions you do not hold"


async def ensure_creator_may_grant_scopes(
    *,
    scopes: Iterable[str],
    request: Request,
    principal: AuthenticatedPrincipal,
    db_session: AsyncSession,
) -> None:
    """Raise ``403`` when ``scopes`` include a privileged scope the creator lacks."""
    required = sorted(
        {PRIVILEGED_SCOPE_PERMISSIONS[s] for s in scopes if s in PRIVILEGED_SCOPE_PERMISSIONS}
    )
    if not required:
        return
    try:
        await require_permission(*required)(request, principal, db_session)
    except HTTPException as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail=SCOPE_GRANT_DENIED_DETAIL
        ) from exc
