"""Safe error codes of question executors (R18-03; moved from the run engine, R18-02).

An executor error stores a short code, never the exception text: provider messages can carry
request details. Transient errors (rate limit, timeout, overload) may be retried by the
caller; everything else is final for the item.
"""

from __future__ import annotations

import asyncio

from app.domains.ai.providers.errors import (
    InvalidProviderResponseError,
    ProviderContextLengthError,
    ProviderInternalError,
    ProviderNotConfiguredError,
    ProviderPolicyBlockedError,
    ProviderQuotaExceededError,
    ProviderTimeoutError,
    ProviderUnavailableError,
)
from app.domains.chat.services.llm_service import (
    PermanentLLMServiceError,
    ProviderBusyLLMServiceError,
    TransientLLMServiceError,
)
from app.domains.evaluations.executors.types import ExecutorError
from app.workers.base_task import PermanentTaskError, TransientTaskError

ERROR_ITEM_FAILED = "item_failed"


class ExecutorFailure(Exception):
    """A failed question whose safe code is already known (never carries exception text)."""

    def __init__(self, code: str, *, transient: bool = False) -> None:
        super().__init__(code)
        self.code = code
        self.transient = transient


MAX_CAUSE_DEPTH = 8


def classify_error(exc: BaseException) -> ExecutorError:
    """The safe error of ``exc``; a generic error is classified by its cause chain (at most
    ``MAX_CAUSE_DEPTH`` links, cycles ignored)."""
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and len(seen) < MAX_CAUSE_DEPTH and id(current) not in seen:
        seen.add(id(current))
        known = _known_error(current)
        if known is not None:
            return known
        current = current.__cause__
    return ExecutorError(ERROR_ITEM_FAILED, False)


def _known_error(exc: BaseException) -> ExecutorError | None:
    if isinstance(exc, ExecutorFailure):
        return ExecutorError(exc.code, exc.transient)
    if isinstance(exc, ProviderBusyLLMServiceError):
        return ExecutorError("provider_busy", True)
    if isinstance(exc, TransientLLMServiceError):
        return ExecutorError("provider_unavailable", True)
    if isinstance(exc, PermanentLLMServiceError):
        return ExecutorError("provider_error", False)
    if isinstance(exc, ProviderQuotaExceededError):
        return ExecutorError("provider_rate_limited", True, exc.retry_after_seconds)
    if isinstance(exc, ProviderTimeoutError | TimeoutError | asyncio.TimeoutError):
        return ExecutorError("provider_timeout", True)
    if isinstance(exc, ProviderUnavailableError):
        # Includes ProviderOverloadedError.
        return ExecutorError(
            "provider_unavailable", True, getattr(exc, "retry_after_seconds", None)
        )
    if isinstance(exc, ProviderInternalError):
        return ExecutorError("provider_internal_error", True)
    if isinstance(exc, ConnectionError | TransientTaskError):
        return ExecutorError("dependency_unavailable", True)
    if isinstance(exc, ProviderPolicyBlockedError):
        return ExecutorError("provider_blocked", False)
    if isinstance(exc, ProviderContextLengthError):
        return ExecutorError("context_too_long", False)
    if isinstance(exc, InvalidProviderResponseError):
        return ExecutorError("invalid_provider_response", False)
    if isinstance(exc, ProviderNotConfiguredError):
        return ExecutorError("provider_not_configured", False)
    if isinstance(exc, PermanentTaskError):
        return ExecutorError("invalid_configuration", False)
    return None
