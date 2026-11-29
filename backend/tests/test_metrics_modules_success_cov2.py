"""Coverage round 2: satellite metrics helpers write exact deltas when metrics are enabled."""

from __future__ import annotations

import importlib
import inspect
from typing import Any

import pytest

from app.core import (
    metrics,
    metrics_billing,
    metrics_realtime,
    metrics_workers,
    tracing_propagation,
)
from app.core.config import settings


@pytest.fixture(autouse=True)
def _metrics_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "metrics_enabled", True)


def _total() -> float:
    """Sum of every counter increment recorded in the shared registry."""
    total = 0.0
    for family in metrics.registry.collect():
        for sample in family.samples:
            if sample.name.endswith("_total"):
                total += sample.value
    return total


def _wrappers() -> list[str]:
    module = importlib.import_module("app.core.metrics_workers")
    out = []
    for name, fn in vars(module).items():
        if (
            inspect.isfunction(fn)
            and fn.__module__ == module.__name__
            and name.startswith("record_")
            and "_inc(" in inspect.getsource(fn)
        ):
            out.append(name)
    return out


@pytest.mark.parametrize("name", _wrappers())
def test_worker_counter_wrappers_increment_exactly_once(name: str) -> None:
    fn = getattr(metrics_workers, name)
    kwargs = {p: "x" for p in inspect.signature(fn).parameters}
    before = _total()
    fn(**kwargs)
    assert _total() == before + 1


def _hits(outcome: str) -> float:
    return float(
        metrics.registry.get_sample_value("rudix_embedding_cache_hits_total", {"outcome": outcome})
        or 0.0
    )


def test_embedding_cache_records_hits_and_misses_independently() -> None:
    before = (_hits("hit"), _hits("miss"))
    metrics_workers.record_embedding_cache(hits=0, misses=3)
    assert (_hits("hit"), _hits("miss")) == (before[0], before[1] + 3)
    metrics_workers.record_embedding_cache(hits=2, misses=0)
    assert (_hits("hit"), _hits("miss")) == (before[0] + 2, before[1] + 3)


def test_reindex_progress_is_clamped_to_unit_interval() -> None:
    def value(generation: int) -> float | None:
        return metrics.registry.get_sample_value(
            "rudix_reindex_progress", {"generation": str(generation)}
        )

    metrics_workers.record_reindex_progress(7, 5, 10)
    assert value(7) == 0.5
    metrics_workers.record_reindex_progress(7, 50, 10)
    assert value(7) == 1.0
    metrics_workers.record_reindex_progress(7, 1, 0)
    assert value(7) == 1.0


def test_realtime_counters_and_gauge_move_with_events() -> None:
    def sample(name: str) -> float:
        return float(metrics.registry.get_sample_value(name) or 0.0)

    reconnects = sample("rudix_realtime_reconnects_total")
    metrics_realtime.record_realtime_reconnect()
    assert sample("rudix_realtime_reconnects_total") == reconnects + 1

    gauge: Any = metrics_realtime.REALTIME_CONNECTIONS
    before = float(gauge._value.get())
    metrics_realtime.realtime_connection_opened()
    metrics_realtime.realtime_connection_opened()
    metrics_realtime.realtime_connection_closed()
    assert float(gauge._value.get()) == before + 1
    metrics_realtime.realtime_connection_closed()


def test_chat_stage_costs_skip_empty_costs_and_count_the_question() -> None:
    def sample(name: str, labels: dict[str, str]) -> float:
        return float(metrics.registry.get_sample_value(name, labels) or 0.0)

    plan = {"plan": "pro"}
    stage = {"stage": "llm", "plan": "pro"}
    q0 = sample("rudix_chat_cost_questions_total", plan)
    c0 = sample("rudix_chat_stage_cost_usd_total", stage)
    metrics_billing.record_chat_stage_costs({"llm": 0.25, "rerank": None, "embed": 0.0}, "pro")
    assert sample("rudix_chat_cost_questions_total", plan) == q0 + 1
    assert sample("rudix_chat_stage_cost_usd_total", stage) == c0 + 0.25


def test_chat_stage_costs_failure_with_no_costs_is_swallowed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _Boom:
        def labels(self, **_kw: Any) -> Any:
            raise RuntimeError("boom")

    logged: list[tuple[Any, ...]] = []

    class _Log:
        def debug(self, *args: Any) -> None:
            logged.append(args)

    monkeypatch.setattr(metrics_billing, "CHAT_COST_QUESTIONS_TOTAL", _Boom())
    monkeypatch.setattr(metrics_billing, "logger", _Log())
    metrics_billing.record_chat_stage_costs({}, None)
    assert logged and logged[0][0].startswith("metrics.record_chat_stage_costs_failed")


def test_first_party_propagator_extract_passes_custom_getter() -> None:
    from opentelemetry import trace
    from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

    class _Getter:
        def get(self, carrier: dict[str, str], key: str) -> list[str] | None:
            value = carrier.get(key.upper())
            return [value] if value else None

        def keys(self, carrier: dict[str, str]) -> list[str]:
            return list(carrier)

    wrapper = tracing_propagation.FirstPartyPropagator(
        TraceContextTextMapPropagator(), {"ok.internal"}
    )
    header = "00-" + "a" * 32 + "-" + "b" * 16 + "-01"
    context = wrapper.extract({"TRACEPARENT": header}, getter=_Getter())
    span_context = trace.get_current_span(context).get_span_context()
    assert format(span_context.trace_id, "032x") == "a" * 32
