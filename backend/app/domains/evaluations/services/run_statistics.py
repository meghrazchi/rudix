"""The statistics settings shared by the run report, reviews and comparisons."""

from __future__ import annotations

from typing import Any

from app.domains.evaluations.metrics.bootstrap import StatsConfig


def stats_config(settings: Any) -> StatsConfig:
    return StatsConfig(
        resamples=settings.evaluation_bootstrap_resamples,
        level=settings.evaluation_confidence_level,
        seed=settings.evaluation_bootstrap_seed,
        group_resamples=settings.evaluation_bootstrap_group_resamples,
        max_work=settings.evaluation_bootstrap_max_work,
    )
