"""Prometheus metrics of organization export and import jobs (1.7.0, R17-12).

Uses the shared ``registry`` of ``app.core.metrics``. Labels are fixed names (kind, outcome,
stage), never organization, job, or archive data.
"""

from __future__ import annotations

import functools
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any

from prometheus_client import Counter, Histogram

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger(__name__)

# kind: export, import_validate, import_apply.
PORTABILITY_KINDS: tuple[str, ...] = ("export", "import_validate", "import_apply")
# What a run function returns, mapped to a counted outcome. ``busy`` and ``skipped`` mean the
# run did not start and are not counted.
_OUTCOMES: dict[str, str] = {
    "completed": "completed",
    "validated": "completed",
    "failed": "failed",
    "validation_failed": "failed",
}

PORTABILITY_JOBS_TOTAL = Counter(
    "rudix_portability_jobs_total",
    "Organization export and import runs that started, by kind and outcome",
    ["kind", "outcome"],
    registry=registry,
)
PORTABILITY_STAGE_SECONDS = Histogram(
    "rudix_portability_stage_duration_seconds",
    "Duration of one stage of an export or import run; stage total is the whole run",
    ["kind", "stage"],
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600, 7200, 21600),
    registry=registry,
)
PORTABILITY_BYTES_TOTAL = Counter(
    "rudix_portability_bytes_total",
    "Stored file bytes exported, or archive bytes validated by an import, by kind",
    ["kind"],
    registry=registry,
)
PORTABILITY_ROWS_TOTAL = Counter(
    "rudix_portability_rows_total",
    "Database rows exported or imported, by kind",
    ["kind"],
    registry=registry,
)


def prime_portability_metrics() -> None:
    """Create every failed and completed series at 0 so ``increase()`` sees the first run."""
    for kind in PORTABILITY_KINDS:
        for outcome in ("completed", "failed", "cancelled"):
            PORTABILITY_JOBS_TOTAL.labels(kind=kind, outcome=outcome)
        PORTABILITY_BYTES_TOTAL.labels(kind=kind)
        PORTABILITY_ROWS_TOTAL.labels(kind=kind)


prime_portability_metrics()


def record_stage(kind: str, stage: str, seconds: float) -> None:
    if not is_metrics_enabled():
        return
    try:
        PORTABILITY_STAGE_SECONDS.labels(kind=kind, stage=stage).observe(max(0.0, seconds))
    except Exception as exc:
        logger.debug("metrics.portability_stage_failed: %s", exc)


def record_volume(kind: str, *, rows: int = 0, nbytes: int = 0) -> None:
    if not is_metrics_enabled():
        return
    try:
        if rows > 0:
            PORTABILITY_ROWS_TOTAL.labels(kind=kind).inc(rows)
        if nbytes > 0:
            PORTABILITY_BYTES_TOTAL.labels(kind=kind).inc(nbytes)
    except Exception as exc:
        logger.debug("metrics.portability_volume_failed: %s", exc)


def record_job(kind: str, outcome: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        PORTABILITY_JOBS_TOTAL.labels(kind=kind, outcome=outcome).inc()
    except Exception as exc:
        logger.debug("metrics.portability_job_failed: %s", exc)


class StageTimer:
    """Observes the duration of each stage when the next one starts or the run finishes."""

    def __init__(self, kind: str) -> None:
        self._kind = kind
        self._stage: str | None = None
        self._started = 0.0

    def enter(self, stage: str) -> None:
        self.finish()
        self._stage = stage
        self._started = time.monotonic()

    def finish(self) -> None:
        if self._stage is not None:
            record_stage(self._kind, self._stage, time.monotonic() - self._started)
            self._stage = None


def track_job(
    kind: str,
) -> Callable[[Callable[..., Awaitable[str]]], Callable[..., Awaitable[str]]]:
    """Count the outcome and the total duration of a ``run_*_job`` coroutine.

    A cancelled task counts as ``cancelled`` and the cancellation propagates unchanged.
    """

    def decorator(func: Callable[..., Awaitable[str]]) -> Callable[..., Awaitable[str]]:
        @functools.wraps(func)
        async def wrapper(*args: Any, **kwargs: Any) -> str:
            started = time.monotonic()
            try:
                result = await func(*args, **kwargs)
            except BaseException as exc:
                cancelled = not isinstance(exc, Exception)
                record_job(kind, "cancelled" if cancelled else "failed")
                record_stage(kind, "total", time.monotonic() - started)
                raise
            outcome = _OUTCOMES.get(result)
            if outcome is not None:
                record_job(kind, outcome)
                record_stage(kind, "total", time.monotonic() - started)
            return result

        return wrapper

    return decorator
