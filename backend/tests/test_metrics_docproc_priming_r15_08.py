"""R15-08: the shadow and rust series exist at 0 before any increment."""

from __future__ import annotations

from app.core import metrics_docproc
from app.core.metrics import registry
from app.workers.ingestion.engines import EngineStage


def test_stage_list_matches_the_engine_stages() -> None:
    assert set(metrics_docproc.DOCPROC_STAGES) == {stage.value for stage in EngineStage}


def test_shadow_and_rust_series_are_exposed_from_start() -> None:
    metrics_docproc.prime_docproc_metrics()
    for stage in metrics_docproc.DOCPROC_STAGES:
        for outcome in ("match", "mismatch"):
            value = registry.get_sample_value(
                "rudix_docproc_shadow_total", {"stage": stage, "outcome": outcome}
            )
            assert value is not None
        assert registry.get_sample_value("rudix_docproc_rust_total", {"stage": stage}) is not None
