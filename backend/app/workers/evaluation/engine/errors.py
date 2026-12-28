"""Safe error codes and retry timing of run items (R18-02).

An item error stores a short code, never the exception text: provider messages can carry
request details. Transient errors (rate limit, timeout, overload) are retried with backoff and
jitter; everything else is final for the item.
"""

from __future__ import annotations

import random

from app.core.config import settings
from app.domains.evaluations.executors.errors import ERROR_ITEM_FAILED, classify_error
from app.domains.evaluations.executors.types import ExecutorError

# R18-03: classification moved to the executor package; the engine keeps its old names.
ClassifiedError = ExecutorError
__all__ = [
    "ERROR_BUDGET",
    "ERROR_ITEM_FAILED",
    "ERROR_QUESTION_CHANGED",
    "ERROR_RATE",
    "ERROR_REFERENCES_MISSING",
    "ERROR_RUN_FAILED",
    "ERROR_STUCK",
    "ERROR_TOO_MANY_ITEMS",
    "ClassifiedError",
    "backoff_seconds",
    "classify_error",
]

ERROR_QUESTION_CHANGED = "question_changed"
ERROR_BUDGET = "budget_exceeded"
ERROR_RATE = "error_rate_exceeded"
ERROR_TOO_MANY_ITEMS = "too_many_items"
ERROR_STUCK = "worker_lost"
ERROR_RUN_FAILED = "run_failed"
ERROR_REFERENCES_MISSING = "reference_missing"
ERROR_ITEMS_SKIPPED = "items_skipped"


def backoff_seconds(attempt: int, *, retry_after: float | None = None) -> float:
    """Delay before attempt ``attempt + 1``: exponential from the base, capped, with jitter
    (up to 25%); a provider ``Retry-After`` raises the floor but never past the cap."""
    base = settings.evaluation_item_retry_base_seconds
    cap = settings.evaluation_item_retry_max_seconds
    delay = min(cap, base * (2 ** max(0, attempt - 1)))
    if retry_after is not None:
        delay = min(cap, max(delay, retry_after))
    return float(delay * (1.0 + random.random() * 0.25))
