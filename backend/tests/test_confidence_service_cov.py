from __future__ import annotations

import pytest

from app.domains.chat.services.confidence_service import ConfidenceService, ConfidenceWeights


def service() -> ConfidenceService:
    return ConfidenceService(medium_threshold=0.5, high_threshold=0.8)


def test_weights_must_sum_to_positive_and_are_normalised() -> None:
    zero = ConfidenceWeights(0.0, 0.0, 0.0, 0.0, 0.0)
    with pytest.raises(ValueError, match="sum must be > 0"):
        ConfidenceService(weights=zero)
    svc = ConfidenceService(weights=ConfidenceWeights(2.0, 2.0, 2.0, 2.0, 2.0))
    assert svc.weights.top_similarity == pytest.approx(0.2)
    assert svc.weights.agreement == pytest.approx(0.2)


@pytest.mark.parametrize(
    ("score", "category"),
    [(0.95, "high"), (0.8, "high"), (0.6, "medium"), (0.5, "medium"), (0.49, "low")],
)
def test_category_thresholds(score: float, category: str) -> None:
    assert service()._category(score) == category


def trust(score: float, **kw: float | bool) -> str:
    args: dict[str, float | bool] = {
        "not_found_signal": False,
        "freshness_multiplier": 1.0,
        "ocr_quality_multiplier": 1.0,
        "conflict_multiplier": 1.0,
    }
    args.update(kw)
    return service()._trust_level(score, **args)  # type: ignore[arg-type]


def test_trust_level_follows_score_and_quality_signals() -> None:
    assert trust(0.99, not_found_signal=True) == "not_found"
    assert trust(0.9) == "high"
    assert trust(0.6) == "medium"
    assert trust(0.3) == "low"
    assert trust(0.3, freshness_multiplier=0.8) == "warning"
    assert trust(0.3, ocr_quality_multiplier=0.7) == "warning"
    assert trust(0.3, conflict_multiplier=0.8) == "warning"
    assert trust(0.3, table_quality_multiplier=0.8) == "warning"
    assert trust(0.3, extraction_quality_multiplier=0.8) == "warning"
    # Mild degradation is not enough to raise a warning.
    assert trust(0.3, freshness_multiplier=0.9, ocr_quality_multiplier=0.85) == "low"
    # A high score is never downgraded by quality signals.
    assert trust(0.9, freshness_multiplier=0.1) == "high"
