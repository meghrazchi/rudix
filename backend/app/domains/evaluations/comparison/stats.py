"""Paired difference of one metric: interval and significance test (R18-07, D20).

Pairs are questions measured in both runs. The interval is a bootstrap of the weighted mean
difference; the test is a paired sign-flip permutation test (exact up to 12 non-zero
differences, seeded Monte Carlo up to 1000, the normal approximation above). A regression is
flagged only when there are at least ``min_pairs`` pairs, the interval excludes zero, the
test is significant at one minus the confidence level and the mean moved the wrong way by
more than the tolerance. With few pairs a bootstrap interval is too narrow to be trusted,
so the block says ``insufficient_data`` instead. No correction for testing several metrics at once is applied.
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from typing import Any

from app.domains.evaluations.metrics.bootstrap import (
    MIN_UNITS,
    StatsConfig,
    Sums,
    bootstrap_many,
)

EXACT_LIMIT = 12
MONTE_CARLO_LIMIT = 1000
MIN_PERMUTATIONS = 200
TEST_EXACT = "sign_flip_exact"
TEST_MONTE_CARLO = "sign_flip_monte_carlo"
TEST_NORMAL = "sign_flip_normal_approximation"
_EPSILON = 1e-12


def sign_flip_p_value(
    differences: Sequence[float], *, permutations: int, max_work: int, seed: str
) -> tuple[float, str]:
    """Two-sided p-value of "the differences are symmetric around zero"."""
    values = [value for value in differences if abs(value) > _EPSILON]
    size = len(values)
    if size == 0:
        return 1.0, TEST_EXACT
    total = sum(values)
    observed = abs(total) - _EPSILON

    def flipped(bits: int) -> float:
        return total - 2.0 * sum(v for index, v in enumerate(values) if bits >> index & 1)

    if size <= EXACT_LIMIT:
        extreme = sum(1 for bits in range(1 << size) if abs(flipped(bits)) >= observed)
        return extreme / (1 << size), TEST_EXACT
    if size <= MONTE_CARLO_LIMIT:
        count = max(MIN_PERMUTATIONS, min(permutations, max_work // size))
        rng = random.Random(seed)
        extreme = sum(1 for _ in range(count) if abs(flipped(rng.getrandbits(size))) >= observed)
        return (extreme + 1) / (count + 1), TEST_MONTE_CARLO
    deviation = math.sqrt(sum(value * value for value in values))
    return math.erfc(abs(total) / deviation / math.sqrt(2.0)), TEST_NORMAL


def paired_difference(
    reference: Sequence[float],
    candidate: Sequence[float],
    weights: Sequence[float],
    *,
    config: StatsConfig,
    tolerance: float,
    permutations: int,
    key: str,
    higher_is_better: bool = True,
    min_pairs: int = MIN_UNITS,
) -> dict[str, Any]:
    """The comparison block of one metric over its paired questions (same order)."""
    n = len(reference)
    total = sum(weights)
    if n == 0 or total <= 0:
        return {"n": 0, "difference": None, "ci": None, "p_value": None}
    differences = [c - r for r, c in zip(reference, candidate, strict=True)]
    weighted = [w * d for w, d in zip(weights, differences, strict=True)]
    difference = sum(weighted) / total
    block: dict[str, Any] = {
        "n": n,
        "reference": round(sum(w * v for w, v in zip(weights, reference, strict=True)) / total, 4),
        "candidate": round(sum(w * v for w, v in zip(weights, candidate, strict=True)) / total, 4),
        "difference": round(difference, 4),
        "ci": None,
        "p_value": None,
        "test": None,
        "regression": False,
        "improvement": False,
        "insufficient_data": n < max(MIN_UNITS, min_pairs),
    }
    if n < MIN_UNITS:
        return block

    def mean(sums: Sums) -> float | None:
        denominator = sums("den")
        return sums("num") / denominator if denominator > 0 else None

    result = bootstrap_many(
        n, {"num": weighted, "den": list(weights)}, {"d": mean}, config=config, key=key
    )
    p_value, test = sign_flip_p_value(
        weighted, permutations=permutations, max_work=config.max_work, seed=f"{config.seed}|{key}"
    )
    block["p_value"] = round(p_value, 6)
    block["test"] = test
    interval = result.intervals.get("d")
    if interval is None:
        block["ci_skipped"] = result.skipped.get("d")
        return block
    block["ci"] = interval.as_dict()
    if block["insufficient_data"]:
        return block
    significant = p_value < 1.0 - config.level
    excludes_zero = interval.low > 0 or interval.high < 0
    signed = difference if higher_is_better else -difference
    block["regression"] = significant and excludes_zero and signed < -tolerance
    block["improvement"] = significant and excludes_zero and signed > tolerance
    return block
