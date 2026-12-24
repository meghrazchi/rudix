"""Shared request helpers of the AI Protect routes (1.9.0)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException, Request, status

from app.auth.models import AuthenticatedPrincipal
from app.domains.ai_security.errors import AiSecurityError


def organization_uuid(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.organization_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="No active organization context"
        ) from exc


def user_uuid(principal: AuthenticatedPrincipal) -> UUID:
    try:
        return UUID(str(principal.user_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Invalid user context"
        ) from exc


def request_id(request: Request) -> str | None:
    value = getattr(request.state, "request_id", None)
    return value if isinstance(value, str) and value else None


@contextmanager
def http_errors() -> Iterator[None]:
    """Map domain refusals to safe HTTP errors."""
    try:
        yield
    except AiSecurityError as exc:
        raise HTTPException(
            status_code=exc.status_code, detail={"code": exc.code, "message": exc.message}
        ) from exc
