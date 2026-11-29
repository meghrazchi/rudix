"""``/security/sessions``: the caller's own sessions (0.9.0, R09-02).

Moved out of ``security_settings.py`` and wired to ``auth_refresh_sessions``: list the
caller's active sessions, revoke one (never the current one), or revoke every other session.
Response shapes are unchanged.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import get_current_principal
from app.auth.models import AuthenticatedPrincipal
from app.auth.session_repository import AuthSessionRepository
from app.db.session import get_db_session
from app.interfaces.http.security_settings import _audit_security, _parse_device

router = APIRouter(prefix="/security", tags=["security"])

_SESSION_REPO = AuthSessionRepository()


class SessionItem(BaseModel):
    id: str
    device: str
    ip_address: str | None
    location: str | None
    created_at: str | None
    last_active_at: str | None
    is_current: bool


class SessionList(BaseModel):
    items: list[SessionItem]


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _current_session(principal: AuthenticatedPrincipal) -> UUID | None:
    try:
        return UUID(principal.auth_session_id) if principal.auth_session_id else None
    except ValueError:
        return None


@router.get("/sessions", response_model=SessionList)
async def get_sessions(
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> SessionList:
    """The caller's active sessions (0.9.0: real rows; API keys have none)."""
    if principal.auth_provider != "app":
        return SessionList(items=[])
    current = _current_session(principal)
    rows = await _SESSION_REPO.list_active_sessions_for_user(
        db, user_id=UUID(principal.user_id), limit=100
    )
    return SessionList(
        items=[
            SessionItem(
                id=str(row.session_id),
                device=row.device_name or _parse_device(row.user_agent),
                ip_address=row.ip_address,
                location=None,
                created_at=_iso(row.created_at),
                last_active_at=_iso(row.last_used_at or row.created_at),
                is_current=row.session_id == current,
            )
            for row in rows
        ]
    )


# ── DELETE /security/sessions/{session_id} ────────────────────────────────────


@router.delete("/sessions/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_session(
    session_id: str,
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> None:
    current = _current_session(principal)
    try:
        target = UUID(session_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Session not found."
        ) from exc
    if target == current or session_id == principal.user_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Cannot revoke the current session — use logout instead.",
        )
    user_id = UUID(principal.user_id)
    row = await _SESSION_REPO.get_active_session_for_user(db, user_id=user_id, session_id=target)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    await _SESSION_REPO.mark_session_revoked(
        db, session_id=target, revoked_at=datetime.now(UTC), reason="revoked_by_user"
    )
    await _audit_security(
        db, principal, request, "auth.session.revoked", {"session_id": session_id}
    )
    await db.commit()


# ── POST /security/sessions/revoke-all ───────────────────────────────────────


class RevokeAllSessionsResponse(BaseModel):
    revoked_count: int


@router.post("/sessions/revoke-all", response_model=RevokeAllSessionsResponse)
async def revoke_all_other_sessions(
    request: Request,
    principal: Annotated[AuthenticatedPrincipal, Depends(get_current_principal)],
    db: Annotated[AsyncSession, Depends(get_db_session)],
) -> RevokeAllSessionsResponse:
    """Revoke every other session of the caller; the current one stays signed in."""
    if principal.auth_provider != "app":
        return RevokeAllSessionsResponse(revoked_count=0)
    count = await _SESSION_REPO.mark_user_sessions_revoked_except(
        db,
        user_id=UUID(principal.user_id),
        keep_session_id=_current_session(principal),
        revoked_at=datetime.now(UTC),
        reason="revoked_by_user",
    )
    await _audit_security(db, principal, request, "auth.session.revoked_all", {"count": count})
    await db.commit()
    return RevokeAllSessionsResponse(revoked_count=count)
