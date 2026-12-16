"""Safe error codes and retry timing of run items (R18-02).

An item error stores a short code, never the exception text: provider messages can carry
request details. Transient errors (rate limit, timeout, overload) are retried with backoff and
jitter; everything else is final for the item.
"""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass

from app.core.config import settings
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
from app.workers.base_task import PermanentTaskError, TransientTaskError

ERROR_ITEM_FAILED = "item_failed"
ERROR_QUESTION_CHANGED = "question_changed"
ERROR_BUDGET = "budget_exceeded"
ERROR_RATE = "error_rate_exceeded"
ERROR_TOO_MANY_ITEMS = "too_many_items"
ERROR_STUCK = "worker_lost"
ERROR_RUN_FAILED = "run_failed"


@dataclass(frozen=True)
class ClassifiedError:
    code: str
    transient: bool
    retry_after_seconds: float | None = None


def classify_error(exc: BaseException) -> ClassifiedError:
    if isinstance(exc, ProviderBusyLLMServiceError):
        return ClassifiedError("provider_busy", True)
    if isinstance(exc, TransientLLMServiceError):
        return ClassifiedError("provider_unavailable", True)
    if isinstance(exc, PermanentLLMServiceError):
        return ClassifiedError("provider_error", False)
    if isinstance(exc, ProviderQuotaExceededError):
        return ClassifiedError("provider_rate_limited", True, exc.retry_after_seconds)
    if isinstance(exc, ProviderTimeoutError | TimeoutError | asyncio.TimeoutError):
        return ClassifiedError("provider_timeout", True)
    if isinstance(exc, ProviderUnavailableError):
        # Includes ProviderOverloadedError.
        return ClassifiedError(
            "provider_unavailable", True, getattr(exc, "retry_after_seconds", None)
        )
    if isinstance(exc, ProviderInternalError):
        return ClassifiedError("provider_internal_error", True)
    if isinstance(exc, ConnectionError | TransientTaskError):
        return ClassifiedError("dependency_unavailable", True)
    if isinstance(exc, ProviderPolicyBlockedError):
        return ClassifiedError("provider_blocked", False)
    if isinstance(exc, ProviderContextLengthError):
        return ClassifiedError("context_too_long", False)
    if isinstance(exc, InvalidProviderResponseError):
        return ClassifiedError("invalid_provider_response", False)
    if isinstance(exc, ProviderNotConfiguredError):
        return ClassifiedError("provider_not_configured", False)
    if isinstance(exc, PermanentTaskError):
        return ClassifiedError("invalid_configuration", False)
    return ClassifiedError(ERROR_ITEM_FAILED, False)


def backoff_seconds(attempt: int, *, retry_after: float | None = None) -> float:
    """Delay before attempt ``attempt + 1``: exponential from the base, capped, with jitter
    (up to 25%); a provider ``Retry-After`` raises the floor but never past the cap."""
    base = settings.evaluation_item_retry_base_seconds
    cap = settings.evaluation_item_retry_max_seconds
    delay = min(cap, base * (2 ** max(0, attempt - 1)))
    if retry_after is not None:
        delay = min(cap, max(delay, retry_after))
    return float(delay * (1.0 + random.random() * 0.25))
