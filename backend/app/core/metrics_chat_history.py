"""Prometheus metrics for follow-up questions (1.2.0, R12-09).

Registered on the shared registry of ``app.core.metrics``. Labels are fixed codes, never ids
or question text.
"""

from __future__ import annotations

import logging

from prometheus_client import Counter

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger(__name__)

# method: no_history, unchanged (deterministic pass), model, fallback, not_grounded (answer
# mode, block, or scope inventory skipped condensing), blocked (the AI policy topic check
# refused the standalone question).
CHAT_HISTORY_CONDENSE_TOTAL = Counter(
    "rudix_chat_history_condense_total",
    "Questions in a session with history mode on, by how the standalone question was obtained",
    ["method"],
    registry=registry,
)
# outcome: updated, up_to_date, conflict (another run moved the summary), session_missing,
# restricted (an older turn cites a document kept from the assistant), failed (model call or
# output).
CHAT_HISTORY_SUMMARY_TOTAL = Counter(
    "rudix_chat_history_summary_total",
    "Session summary task runs by outcome",
    ["outcome"],
    registry=registry,
)


def record_chat_history_condense(method: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        CHAT_HISTORY_CONDENSE_TOTAL.labels(method=method).inc()
    except Exception as exc:  # pragma: no cover - prometheus label errors only
        logger.debug("metrics.chat_history_condense_failed: %s", exc)


def record_chat_history_summary(outcome: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        CHAT_HISTORY_SUMMARY_TOTAL.labels(outcome=outcome).inc()
    except Exception as exc:  # pragma: no cover - prometheus label errors only
        logger.debug("metrics.chat_history_summary_failed: %s", exc)
