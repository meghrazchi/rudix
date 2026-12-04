"""Anthropic SDK errors as provider-neutral errors (R11-05).

Messages name the status code and the API's error type only. The SDK's own message can echo
request content, so it is never copied; neither is any header or key material.
"""

from __future__ import annotations

import re

from anthropic import APIConnectionError, APIStatusError, APITimeoutError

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

_ERROR_TYPE_RE = re.compile(r"^[a-z_]{1,64}$")
_CONTEXT_MARKERS = (
    "prompt is too long",
    "context window",
    "context length",
    "too many tokens",
    "maximum context",
)


def _error_type(exc: APIStatusError) -> str | None:
    body = exc.body
    error = body.get("error") if isinstance(body, dict) else None
    kind = error.get("type") if isinstance(error, dict) else None
    if isinstance(kind, str) and _ERROR_TYPE_RE.fullmatch(kind):
        return kind
    return None


def _describe(what: str, status: int, error_type: str | None) -> str:
    suffix = f", {error_type}" if error_type else ""
    return f"Anthropic {what} (status {status}{suffix})"


def _is_context_length(exc: APIStatusError) -> bool:
    message = str(getattr(exc, "message", "") or "").lower()
    return any(marker in message for marker in _CONTEXT_MARKERS)


def _from_status(exc: APIStatusError) -> ProviderError:
    status = int(exc.status_code)
    kind = _error_type(exc)
    if status == 401:
        return ProviderAuthenticationError(_describe("rejected the API key", status, kind))
    if status == 403:
        return ProviderPolicyBlockedError(_describe("denied the request", status, kind))
    if status == 413 or (status == 400 and _is_context_length(exc)):
        return ProviderContextLengthError(
            _describe("request exceeds the context window", status, kind)
        )
    retry_after = retry_after_from_headers(getattr(exc.response, "headers", None))
    if status == 429:
        return ProviderQuotaExceededError(
            _describe("rate limit exceeded", status, kind), retry_after_seconds=retry_after
        )
    if status == 529 or kind == "overloaded_error":
        return ProviderOverloadedError(
            _describe("is overloaded", status, kind), retry_after_seconds=retry_after
        )
    if status == 504:
        return ProviderTimeoutError(_describe("timed out", status, kind))
    if status == 500:
        return ProviderInternalError(_describe("internal error", status, kind))
    if status > 500:
        return ProviderUnavailableError(_describe("is unavailable", status, kind))
    return InvalidProviderResponseError(_describe("rejected the request", status, kind))


def translate_error(exc: Exception) -> ProviderError:
    """Map an exception raised by the Anthropic SDK (or the network) to a provider error."""
    if isinstance(exc, ProviderError):
        return exc
    if isinstance(exc, APITimeoutError):
        return ProviderTimeoutError("Anthropic request timed out")
    if isinstance(exc, APIConnectionError):
        return ProviderUnavailableError("Anthropic is unreachable")
    if isinstance(exc, APIStatusError):
        return _from_status(exc)
    if isinstance(exc, OSError):
        return ProviderUnavailableError("Network error reaching Anthropic")
    return ProviderInternalError(f"Unexpected Anthropic error ({type(exc).__name__})")
