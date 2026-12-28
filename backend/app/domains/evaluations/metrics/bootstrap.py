"""Percentile bootstrap confidence intervals with the standard library (R18-05, D20).

The resampling unit is a question (or an item for operational numbers), drawn with
replacement. One index list is drawn per resample and every metric of the scope is evaluated
on it (``bootstrap_many``), so the cost is one draw per resample plus a C-speed ``sum`` per
column, not one loop per metric. ``random.Random`` is seeded from a fixed base seed plus a
key naming the scope, so the same stored items always give the same intervals (also after a
resume), and the order in which scopes are computed does not matter.

A resample in which a statistic is undefined (for example a precision with no refusals) is
left out of that statistic's distribution. The interval is reported only when at least half
of the resamples were valid, and ``valid_share`` records the share. A scope above the work
cap (``size * resamples``) gets no intervals; the reason is recorded (``SKIP_*``).
"""

from __future__ import annotations

import math
import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from operator import itemgetter

MIN_UNITS = 2
MIN_VALID_SHARE = 0.5
SKIP_TOO_FEW = "too_few_units"
SKIP_WORK_CAP = "work_cap"
SKIP_UNDEFINED = "undefined_in_resamples"
SKIP_NO_VALUE = "no_value"

Sums = Callable[[str], float]
Statistic = Callable[[Sums], float | None]


@dataclass(frozen=True)
class StatsConfig:
    resamples: int = 1000
    level: float = 0.95
    seed: int = 1801
    group_resamples: int = 200
    max_work: int = 10_000_000

    def for_groups(self) -> StatsConfig:
        return StatsConfig(
            resamples=self.group_resamples,
            level=self.level,
            seed=self.seed,
            group_resamples=self.group_resamples,
            max_work=self.max_work,
        )

    def as_dict(self) -> dict[str, object]:
        return {
            "method": "bootstrap_percentile",
            "resamples": self.resamples,
            "group_resamples": self.group_resamples,
            "max_work": self.max_work,
            "level": self.level,
            "seed": self.seed,
            "resampling_unit": {"quality": "question", "operations": "item"},
            "undefined_resamples": "left out; interval only when at least half are valid",
        }


@dataclass(frozen=True)
class Interval:
    low: float
    high: float
    level: float
    resamples: int
    valid_share: float = 1.0

    def as_dict(self) -> dict[str, float | int]:
        return {
            "low": round(self.low, 4),
            "high": round(self.high, 4),
            "level": self.level,
            "resamples": self.resamples,
            "valid_share": round(self.valid_share, 4),
        }


@dataclass(frozen=True)
class Intervals:
    """The intervals of a scope and, for a statistic without one, the reason."""

    intervals: dict[str, Interval]
    skipped: dict[str, str]


def _percentile_interval(values: list[float], config: StatsConfig, resamples: int) -> Interval:
    values.sort()
    tail = (1.0 - config.level) / 2.0
    low = values[min(len(values) - 1, math.floor(tail * len(values)))]
    high = values[max(0, math.ceil((1.0 - tail) * len(values)) - 1)]
    return Interval(low, high, config.level, resamples, len(values) / resamples)


class _Resample:
    """The column sums over one resample (each computed once)."""

    __slots__ = ("_cache", "_columns", "_pick")

    def __init__(
        self, columns: Mapping[str, Sequence[float]], pick: Callable[..., tuple[float, ...]]
    ) -> None:
        self._columns = columns
        self._pick = pick
        self._cache: dict[str, float] = {}

    def __call__(self, column: str) -> float:
        if column not in self._cache:
            self._cache[column] = sum(self._pick(self._columns[column]))
        return self._cache[column]


def bootstrap_many(
    size: int,
    columns: Mapping[str, Sequence[float]],
    statistics: Mapping[str, Statistic],
    *,
    config: StatsConfig,
    key: str,
) -> Intervals:
    """Intervals of several statistics over the same resamples.

    ``columns`` are per-unit arrays (length ``size``); a statistic receives ``sums(name)``,
    the sum of that column over the resampled units, and returns a number or ``None``.
    """
    names = list(statistics)
    if size < MIN_UNITS:
        return Intervals({}, dict.fromkeys(names, SKIP_TOO_FEW))
    if size * config.resamples > config.max_work:
        return Intervals({}, dict.fromkeys(names, SKIP_WORK_CAP))
    rng = random.Random(f"{config.seed}|{key}")
    population = range(size)
    draws: dict[str, list[float]] = {name: [] for name in names}
    for _ in range(config.resamples):
        sums = _Resample(columns, itemgetter(*rng.choices(population, k=size)))
        for name in names:
            value = statistics[name](sums)
            if value is not None:
                draws[name].append(value)
    intervals: dict[str, Interval] = {}
    skipped: dict[str, str] = {}
    for name, values in draws.items():
        if len(values) < config.resamples * MIN_VALID_SHARE or not values:
            skipped[name] = SKIP_UNDEFINED
        else:
            intervals[name] = _percentile_interval(values, config, config.resamples)
    return Intervals(intervals, skipped)
