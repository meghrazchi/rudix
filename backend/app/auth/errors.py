class AuthenticationError(Exception):
    """Raised when a request cannot be authenticated."""


class AuthorizationError(Exception):
    """Raised when an authenticated principal lacks required permissions."""


class CodedAuthorizationError(AuthorizationError):
    """An authorization refusal with a stable error code (0.9.0: ``mfa_enrolment_required``).

    ``get_current_principal`` answers 403 with ``{"code": ..., "message": ...}`` for it.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
