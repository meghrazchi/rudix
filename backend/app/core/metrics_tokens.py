"""Prometheus metrics of token use per question and of the calls that were avoided.

Registered on the shared registry of ``app.core.metrics``. Labels are fixed codes (stage,
token profile, result), never ids. Tokens by stage and the cached share come from
``rudix_chat_tokens_total{stage,kind}`` (``kind="cached"`` over ``kind="prompt"``).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from prometheus_client import Counter, Histogram

from app.core.metrics import is_metrics_enabled, registry

logger = logging.getLogger(__name__)

CHAT_QUESTION_TOKENS = Histogram(
    "rudix_chat_question_tokens",
    "Input and output tokens of all model calls of one question, by token profile",
    ["profile"],
    buckets=(0, 1_000, 2_000, 4_000, 6_000, 8_000, 12_000, 16_000, 24_000, 32_000, 64_000),
    registry=registry,
)
CHAT_QUESTION_CALLS = Histogram(
    "rudix_chat_question_model_calls",
    "Model calls (embedding included) of one question, by token profile",
    ["profile"],
    buckets=(0, 1, 2, 3, 4, 5, 6, 8, 10, 15, 20),
    registry=registry,
)
CHAT_MODEL_CALLS_TOTAL = Counter(
    "rudix_chat_model_calls_total",
    "Model calls of chat questions by pipeline stage",
    ["stage"],
    registry=registry,
)
# result: shared (the answer of the identical running question was reused), not_reusable (it
# finished without a cacheable answer), timeout.
CHAT_SINGLE_FLIGHT_TOTAL = Counter(
    "rudix_chat_single_flight_total",
    "Questions that waited for an identical question in the same process, by result",
    ["result"],
    registry=registry,
)
GRAPH_EXTRACTION_CACHE_TOTAL = Counter(
    "rudix_graph_extraction_cache_total",
    "Graph extraction batches looked up in the extraction cache, by result (hit, miss)",
    ["result"],
    registry=registry,
)


def record_question_tokens(profile: str, entries: Iterable[tuple[str, int, int]]) -> None:
    """One finished question: ``entries`` is ``(stage, calls, tokens)`` per ledger entry."""
    if not is_metrics_enabled():
        return
    try:
        total_calls = total_tokens = 0
        for stage, calls, tokens in entries:
            total_calls += calls
            total_tokens += tokens
            CHAT_MODEL_CALLS_TOTAL.labels(stage=stage).inc(calls)
        CHAT_QUESTION_TOKENS.labels(profile=profile).observe(total_tokens)
        CHAT_QUESTION_CALLS.labels(profile=profile).observe(total_calls)
    except Exception as exc:  # pragma: no cover - prometheus label errors only
        logger.debug("metrics.question_tokens_failed: %s", exc)


def record_single_flight(result: str) -> None:
    if is_metrics_enabled():
        CHAT_SINGLE_FLIGHT_TOTAL.labels(result=result).inc()


def record_graph_extraction_cache(result: str) -> None:
    if is_metrics_enabled():
        GRAPH_EXTRACTION_CACHE_TOTAL.labels(result=result).inc()
