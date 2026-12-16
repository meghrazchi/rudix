"""Percentile bootstrap confidence intervals with the standard library (R18-05, D20).

The resampling unit is a question (or an item for operational numbers), drawn with
replacement. ``random.Random`` is seeded from a fixed base seed plus a key naming the metric
and scope, so the same stored items always give the same interval (also after a resume), and
the order in which metrics are computed does not matter.
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Sequence
from dataclasses import dataclass

MIN_UNITS = 2
MIN_VALID_SHARE = 0.5


@dataclass(frozen=True)
class StatsConfig:
    resamples: int = 1000
    level: float = 0.95
    seed: int = 1801

    def as_dict(self) -> dict[str, object]:
        return {
            "method": "bootstrap_percentile",
            "resamples": self.resamples,
            "level": self.level,
            "seed": self.seed,
            "resampling_unit": "question",
        }


@dataclass(frozen=True)
class Interval:
    low: float
    high: float
    level: float
    resamples: int

    def as_dict(self) -> dict[str, float | int]:
        return {
            "low": round(self.low, 4),
            "high": round(self.high, 4),
            "level": self.level,
            "resamples": self.resamples,
        }


def bootstrap_interval(
    size: int,
    statistic: Callable[[Sequence[int]], float | None],
    *,
    config: StatsConfig,
    key: str,
) -> Interval | None:
    """The interval of ``statistic`` (a function of resampled unit indexes); ``None`` when
    there are fewer than two units or the statistic is undefined in most resamples."""
    if size < MIN_UNITS:
        return None
    rng = random.Random(f"{config.seed}|{key}")
    population = range(size)
    values: list[float] = []
    for _ in range(config.resamples):
        value = statistic(rng.choices(population, k=size))
        if value is not None:
            values.append(value)
    if len(values) < config.resamples * MIN_VALID_SHARE:
        return None
    values.sort()
    tail = (1.0 - config.level) / 2.0
    low = values[min(len(values) - 1, math.floor(tail * len(values)))]
    high = values[max(0, math.ceil((1.0 - tail) * len(values)) - 1)]
    return Interval(low, high, config.level, config.resamples)
