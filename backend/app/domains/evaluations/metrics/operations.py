"""Operational numbers of one item and percentiles over items (R18-05).

Read from what the executors already stored: stage latencies, tokens, provider calls, cost.
An absent number stays ``None`` (the legacy executor has no call ledger).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Nearest-rank percentile (``fraction`` 0.5 is the median); ``None`` for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return float(ordered[max(0, math.ceil(fraction * len(ordered)) - 1)])


def _number(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def stage_latencies(raw: Any) -> dict[str, float]:
    """Stage name to milliseconds; ``total`` (or the pipeline's ``evaluation_total``) is the
    end-to-end figure and is always reported as ``total``."""
    if not isinstance(raw, Mapping):
        return {}
    out: dict[str, float] = {}
    for stage, value in raw.items():
        number = _number(value)
        if number is not None and number >= 0 and isinstance(stage, str):
            out["total" if stage == "evaluation_total" else stage] = number
    return out


def item_operations(details: Mapping[str, Any], *, latency_ms: float | None) -> dict[str, Any]:
    stages = stage_latencies(details.get("latencies_ms"))
    if "total" not in stages and latency_ms is not None:
        stages["total"] = float(latency_ms)
    return {
        "latency_ms": stages,
        "input_tokens": _number(details.get("token_input_count")),
        "output_tokens": _number(details.get("token_output_count")),
        "model_calls": _number(details.get("llm_call_count")),
        "cost_usd": _number(details.get("cost_usd")),
    }
