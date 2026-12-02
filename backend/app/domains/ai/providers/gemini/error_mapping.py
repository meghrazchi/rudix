"""Gemini SDK errors as provider-neutral errors (R11-06).

Messages name the HTTP status code and the API's status token (``RESOURCE_EXHAUSTED``) only.
The SDK's own message and ``str(exc)`` carry the response body, which can echo request
content, so neither is ever copied; nor is any header or key material.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Iterator
from typing import Any, NoReturn

import httpx
from google.genai import errors as genai_errors

from app.core.logging import get_logger
from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderAuthenticationError,
    ProviderContextLengthError,
    ProviderError,
    ProviderInternalError,
    ProviderOverloadedError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    retry_after_from_headers,
)

logger = get_logger("ai.providers.gemini")

AuthFailureHook = Callable[[], Awaitable[None]]

_STATUS_RE = re.compile(r"^[A-Z_]{1,64}$")
_RETRY_DELAY_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)s\s*$")
# ErrorInfo reasons Google returns for a bad key (on 400 INVALID_ARGUMENT or 403).
_AUTH_REASONS = frozenset({"API_KEY_INVALID", "API_KEY_EXPIRED", "API_KEY_SERVICE_BLOCKED"})
_AUTH_MARKERS = ("api key not valid", "api key expired", "invalid api key")
_CONTEXT_MARKERS = (
    "exceeds the maximum number of tokens",
    "input token count",
    "context window",
    "context length",
    "too many tokens",
)


def _status_token(exc: genai_errors.APIError) -> str | None:
    status = getattr(exc, "status", None)
    if isinstance(status, str) and _STATUS_RE.fullmatch(status):
        return status
    return None


def _message(exc: genai_errors.APIError) -> str:
    return str(getattr(exc, "message", "") or "").lower()


def _error_details(exc: genai_errors.APIError) -> Iterator[dict[str, Any]]:
    """The ``error.details`` entries of the response body (google.rpc status details)."""
    body = getattr(exc, "details", None)
    if not isinstance(body, dict):
        return
    # The SDK keeps the response body as is: ``{"error": {...}}`` or the error object itself.
    error = body.get("error", body)
    details = error.get("details") if isinstance(error, dict) else None
    if not isinstance(details, list):
        return
    for item in details:
        if isinstance(item, dict):
            yield item


def _is_auth_failure(exc: genai_errors.APIError, code: int) -> bool:
    if code == 401:
        return True
    if code not in {400, 403}:
        return False
    if any(item.get("reason") in _AUTH_REASONS for item in _error_details(exc)):
        return True
    message = _message(exc)
    return any(marker in message for marker in _AUTH_MARKERS)


def _retry_delay(exc: genai_errors.APIError) -> float | None:
    """``RetryInfo.retryDelay`` (``"37s"``) from the body, else the ``Retry-After`` header."""
    for item in _error_details(exc):
        if not str(item.get("@type", "")).endswith("google.rpc.RetryInfo"):
            continue
        match = _RETRY_DELAY_RE.fullmatch(str(item.get("retryDelay", "")))
        if match is not None:
            return float(match.group(1))
    return retry_after_from_headers(getattr(getattr(exc, "response", None), "headers", None))


def _describe(what: str, code: int, status: str | None) -> str:
    suffix = f", {status}" if status else ""
    return f"Gemini {what} (status {code}{suffix})"


def _from_api_error(exc: genai_errors.APIError) -> ProviderError:
    code = int(getattr(exc, "code", 0) or 0)
    status = _status_token(exc)
    if _is_auth_failure(exc, code):
        return ProviderAuthenticationError(_describe("rejected the API key", code, status))
    if code == 403:
        return ProviderPolicyBlockedError(_describe("denied the request", code, status))
    message = _message(exc)
    if code == 413 or (code == 400 and any(m in message for m in _CONTEXT_MARKERS)):
        return ProviderContextLengthError(
            _describe("request exceeds the context window", code, status)
        )
    if code == 429:
        return ProviderQuotaExceededError(
            _describe("rate limit exceeded", code, status), retry_after_seconds=_retry_delay(exc)
        )
    if code == 503:
        return ProviderOverloadedError(
            _describe("is overloaded", code, status), retry_after_seconds=_retry_delay(exc)
        )
    if code == 504:
        return ProviderTimeoutError(_describe("timed out", code, status))
    if code == 500:
        return ProviderInternalError(_describe("internal error", code, status))
    if code > 500:
        return ProviderUnavailableError(_describe("is unavailable", code, status))
    return InvalidProviderResponseError(_describe("rejected the request", code, status))


def translate_error(exc: Exception) -> ProviderError:
    """Map an exception raised by the Gemini SDK (or the network) to a provider error."""
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, genai_errors.APIError):
        return _from_api_error(exc)
    if isinstance(exc, httpx.TimeoutException | TimeoutError):
        return ProviderTimeoutError("Gemini request timed out")
    if isinstance(exc, httpx.TransportError | OSError):
        return ProviderUnavailableError("Gemini is unreachable")
    return ProviderInternalError(f"Unexpected Gemini error ({type(exc).__name__})")


async def raise_safely(exc: Exception, on_auth_failure: AuthFailureHook | None) -> NoReturn:
    """Raise ``exc`` as a provider error, calling the auth-failure hook first when the key
    was rejected. A failing hook is logged by type only and never masks the error."""
    error = translate_error(exc)
    if isinstance(error, ProviderAuthenticationError) and on_auth_failure is not None:
        try:
            await on_auth_failure()
        except Exception as hook_exc:
            logger.warning("gemini.auth_failure_hook_failed error=%s", type(hook_exc).__name__)
    if error is exc:
        raise error
    raise error from exc
