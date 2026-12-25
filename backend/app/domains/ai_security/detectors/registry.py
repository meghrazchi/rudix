"""Which detectors exist in this build (R19-03).

A detector that this build does not have is simply not registered: the API lists it as
unavailable and refuses a policy for it, and nothing pretends to check for it.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.core.metrics_ai_security import DETECTOR_ERRORS_TOTAL
from app.domains.ai_security.detectors.base import Detector, Thresholds
from app.domains.ai_security.detectors.builtin import (
    BroadSharing,
    CrossScopeExposure,
    DataHarvesting,
    MassDestructiveWrites,
)
from app.domains.ai_security.detectors.content import RestrictedTopic, SensitiveOutput
from app.models.ai_security import DetectorKey

_detectors: dict[DetectorKey, Detector[Any]] = {}


def register(detector: Detector[Any]) -> None:
    if detector.key in _detectors:
        raise ValueError(f"detector {detector.key.value} is already registered")
    _detectors[detector.key] = detector
    DETECTOR_ERRORS_TOTAL.labels(detector=detector.key.value)  # starts at 0 for the alert


def get(key: str) -> Detector[Any] | None:
    return _detectors.get(DetectorKey(key))


def available() -> list[Detector[Any]]:
    return list(_detectors.values())


def parse_thresholds(detector: Detector[Any], raw: dict[str, Any]) -> Thresholds:
    """The stored thresholds, or the defaults when a stored value is no longer valid."""
    try:
        return detector.thresholds.model_validate(raw)
    except ValidationError:
        return detector.thresholds()  # type: ignore[call-arg]


for _detector in (
    CrossScopeExposure,
    MassDestructiveWrites,
    DataHarvesting,
    BroadSharing,
    RestrictedTopic,
    SensitiveOutput,
):
    register(_detector())
