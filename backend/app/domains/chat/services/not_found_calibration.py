"""Not-found threshold calibration on an evaluation set (1.2.0, R12-10).

A sample is the pre-generation confidence score of one evaluation question and whether the
corpus can answer it. The pipeline refuses when the score is below the threshold, so a
threshold is right for an answerable question when the score reaches it and for an
unanswerable one when the score falls below it. The refusal accuracy of a threshold is the
share of right decisions. The calibrated threshold maximises it; among equals the one closest
to the current threshold wins (the smallest change), then the lower one.

The result is a recommendation for a RAG profile ``not_found_threshold``; it is recorded in
``docs/roadmap/V1_2_0_TOKEN_BASELINE.md`` together with the evaluation set it came from. No
threshold is derived without samples.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import pairwise


@dataclass(frozen=True)
class CalibrationSample:
    confidence_score: float
    answerable: bool


@dataclass(frozen=True)
class CalibrationResult:
    threshold: float
    refusal_accuracy: float
    current_threshold: float
    current_refusal_accuracy: float
    sample_count: int


def refusal_accuracy(samples: Sequence[CalibrationSample], threshold: float) -> float:
    if not samples:
        return 0.0
    right = sum(1 for s in samples if (s.confidence_score >= threshold) == s.answerable)
    return right / len(samples)


def _candidates(samples: Sequence[CalibrationSample]) -> list[float]:
    scores = sorted({s.confidence_score for s in samples})
    midpoints = [(low + high) / 2 for low, high in pairwise(scores)]
    return [0.0, *scores, *midpoints]


def calibrate_not_found_threshold(
    samples: Sequence[CalibrationSample], *, current_threshold: float
) -> CalibrationResult:
    """Pick the threshold with the best refusal accuracy; raises ``ValueError`` when empty."""
    if not samples:
        raise ValueError("calibration needs at least one sample")
    best = min(
        _candidates(samples),
        key=lambda t: (-refusal_accuracy(samples, t), abs(t - current_threshold), t),
    )
    return CalibrationResult(
        threshold=best,
        refusal_accuracy=refusal_accuracy(samples, best),
        current_threshold=current_threshold,
        current_refusal_accuracy=refusal_accuracy(samples, current_threshold),
        sample_count=len(samples),
    )
