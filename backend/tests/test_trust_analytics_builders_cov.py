"""Unit coverage for the trust analytics aggregation helpers (pure functions)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

import tests.cov_http_helpers  # noqa: F401  (sets required env before app imports)
from app.interfaces.http import admin_trust_analytics as ta


def _event(meta: object, created: datetime | None = None) -> SimpleNamespace:
    return SimpleNamespace(metadata_json=meta, created_at=created)


def test_distribution_counts_every_level_and_defaults_unknown_to_low() -> None:
    events = [
        _event({"trust_level": "high"}),
        _event({"trust_level": "high"}),
        _event({"trust_level": "medium"}),
        _event({"trust_level": "low"}),
        _event({"trust_level": "warning"}),
        _event({"trust_level": "not_found"}),
        _event({"trust_level": "mystery"}),  # unknown -> low
        _event(None),  # non-dict metadata -> low
    ]
    dist = ta._build_distribution(events)  # type: ignore[arg-type]
    assert (dist.high_count, dist.medium_count, dist.low_count) == (2, 1, 3)
    assert (dist.warning_count, dist.not_found_count) == (1, 1)
    assert dist.high_pct == pytest.approx(0.25)
    assert dist.low_pct == pytest.approx(0.375)
    assert dist.warning_pct == pytest.approx(0.125)


def test_warning_breakdown_counts_each_flag_independently() -> None:
    events = [
        _event(
            {
                "stale_source_warning": True,
                "conflict_detected": True,
                "ocr_warning": True,
                "extraction_warning": True,
                "processing_warning": True,
                "evidence_quality_warning": True,
                "citation_validation_failed": True,
            }
        ),
        _event({"processing_warning": True, "citation_validation_failed": True}),
        _event({"stale_source_warning": False}),
        _event("not-a-dict"),
    ]
    w = ta._build_warnings(events)  # type: ignore[arg-type]
    assert w.stale_source_count == 1
    assert w.conflict_count == 1
    assert w.ocr_count == 1
    assert w.extraction_count == 1
    assert w.processing_count == 2
    assert w.evidence_quality_count == 1
    assert w.citation_validation_failed_count == 2


def test_daily_trends_buckets_by_day_and_fills_gaps() -> None:
    d1 = datetime(2026, 3, 1, 10, tzinfo=UTC)
    d3 = datetime(2026, 3, 3, 9, tzinfo=UTC)
    events = [
        _event(
            {
                "trust_level": "high",
                "confidence_score": 0.9,
                "citation_support_score": 0.8,
            },
            d1,
        ),
        _event({"trust_level": "not_found", "not_found": True, "confidence_score": 0.1}, d1),
        _event({"trust_level": "warning"}, d3),
        _event({"trust_level": "high"}, None),  # no timestamp: skipped
    ]
    points = ta._build_daily_trends(events, date(2026, 3, 1), date(2026, 3, 3))  # type: ignore[arg-type]
    assert [p.date for p in points] == [date(2026, 3, 1), date(2026, 3, 2), date(2026, 3, 3)]
    first, gap, last = points
    assert first.answer_count == 2
    assert first.not_found_count == 1
    assert first.not_found_rate == pytest.approx(0.5)
    assert first.avg_confidence_score == pytest.approx(0.5)
    assert first.avg_citation_support_score == pytest.approx(0.8)
    assert (first.high_trust_count, first.low_trust_count) == (1, 1)
    assert gap.answer_count == 0
    assert gap.avg_confidence_score is None and gap.not_found_rate is None
    assert last.answer_count == 1 and last.low_trust_count == 1


def test_safe_metric_readers_tolerate_bad_values() -> None:
    meta = {"f": 0.5, "s": "0.5", "nan": float("nan"), "b": 1, "i": 7.9, "str_i": "7", "j": None}
    assert ta._safe_float(meta, "f") == pytest.approx(0.5)
    assert ta._safe_float(meta, "s") is None  # numeric strings are not coerced
    assert ta._safe_float(meta, "nan") is None
    assert ta._safe_float(meta, "missing") is None
    assert ta._safe_bool(meta, "b") is True
    assert ta._safe_bool(meta, "missing") is False
    assert ta._safe_int(meta, "i") == 7
    assert ta._safe_int(meta, "str_i") == 0
    assert ta._safe_int(meta, "j") == 0
    assert ta._mean_or_none([]) is None
    assert ta._mean_or_none([1.0, 2.0]) == pytest.approx(1.5)
    assert ta._safe_pct(1, 0) is None
    assert ta._safe_pct(1, 3) == pytest.approx(0.3333)
