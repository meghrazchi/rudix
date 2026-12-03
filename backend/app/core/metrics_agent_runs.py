"""Prometheus metrics of agent runs (1.3.0, R13-07).

- ``rudix_agent_steps_total{kind}``: ledger steps by kind (``model``, ``tool``, ``final``);
- ``rudix_agent_run_tokens{status}``: tokens of a finished run (histogram);
- ``rudix_agent_budget_exhausted_total{kind}``: runs ended by a budget (``steps``,
  ``tool_calls``, ``runtime``, ``tokens``, ``cost``, ``repeated_calls``, ``unknown``).

Tool calls are counted by ``rudix_agent_tool_calls_total`` (``app.core.metrics``). No
organization, user, or run label: cardinality.
"""

from __future__ import annotations

import logging

from prometheus_client import Counter, Histogram

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger(__name__)

AGENT_STEPS_TOTAL = Counter(
    "rudix_agent_steps_total",
    "Agent run steps by kind (model call, tool step, final answer)",
    ["kind"],
    registry=registry,
)

AGENT_RUN_TOKENS = Histogram(
    "rudix_agent_run_tokens",
    "Tokens used by a finished agent run, by final status",
    ["status"],
    buckets=(500, 1_000, 2_500, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000),
    registry=registry,
)

AGENT_BUDGET_EXHAUSTED_TOTAL = Counter(
    "rudix_agent_budget_exhausted_total",
    "Agent runs ended by a budget, by budget kind",
    ["kind"],
    registry=registry,
)


def record_agent_step(kind: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        AGENT_STEPS_TOTAL.labels(kind=kind).inc()
    except Exception as exc:
        logger.debug("metrics.record_agent_step_failed: %s", exc)


def record_agent_run_tokens(status: str, tokens: int) -> None:
    if not is_metrics_enabled():
        return
    try:
        AGENT_RUN_TOKENS.labels(status=status).observe(max(0, tokens))
    except Exception as exc:
        logger.debug("metrics.record_agent_run_tokens_failed: %s", exc)


def record_agent_budget_exhausted(kind: str) -> None:
    if not is_metrics_enabled():
        return
    try:
        AGENT_BUDGET_EXHAUSTED_TOTAL.labels(kind=kind).inc()
    except Exception as exc:
        logger.debug("metrics.record_agent_budget_exhausted_failed: %s", exc)
