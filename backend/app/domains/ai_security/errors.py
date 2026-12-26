"""Safe domain errors of AI Protect; the HTTP layer maps ``status_code`` one to one."""

from __future__ import annotations


class AiSecurityError(Exception):
    """An expected refusal. ``message`` is safe to return to the caller."""

    status_code = 422

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class NotFoundError(AiSecurityError):
    """Missing, or it belongs to another organization (the two are never told apart)."""

    status_code = 404


class ConflictError(AiSecurityError):
    status_code = 409


class ForbiddenError(AiSecurityError):
    status_code = 403
