"""Coverage round 2: Prometheus recording helpers are safe no-ops and never raise."""

from __future__ import annotations

import inspect
import typing
from collections.abc import Callable
from typing import Any

import pytest

from app.core import metrics

_BOOM = RuntimeError("prometheus exploded")


class _ExplodingMetric:
    def _boom(self, *_a: Any, **_k: Any) -> Any:
        raise _BOOM

    labels = inc = dec = set = observe = info = _boom


class _RecordingLogger:
    def __init__(self) -> None:
        self.debug_calls: list[tuple[Any, ...]] = []

    def debug(self, *args: Any, **_kwargs: Any) -> None:
        self.debug_calls.append(args)


def _recorders() -> list[tuple[str, Callable[..., Any]]]:
    out: list[tuple[str, Callable[..., Any]]] = []
    for name, fn in vars(metrics).items():
        if not inspect.isfunction(fn) or fn.__module__ != metrics.__name__:
            continue
        if name.startswith("_") or name == "is_metrics_enabled":
            continue
        if f'"metrics.{name}_failed' not in inspect.getsource(fn):
            continue
        out.append((name, fn))
    return out


def _fill_args(fn: Callable[..., Any]) -> dict[str, Any]:
    hints = typing.get_type_hints(fn)
    kwargs: dict[str, Any] = {}
    for pname, param in inspect.signature(fn).parameters.items():
        hint = hints.get(pname, str)
        flat = {hint, *typing.get_args(hint)} - {type(None)}
        if bool in flat:
            kwargs[pname] = True
        elif int in flat:
            kwargs[pname] = 1
        elif float in flat:
            kwargs[pname] = 1.0
        elif str in flat:
            kwargs[pname] = "x"
        elif param.default is not inspect.Parameter.empty:
            kwargs[pname] = param.default
        else:
            kwargs[pname] = "x"
    return kwargs


RECORDERS = _recorders()


def test_recorder_discovery_finds_the_helpers() -> None:
    names = {name for name, _fn in RECORDERS}
    assert {"record_agent_run", "record_celery_task", "set_dependency_readiness"} <= names
    assert len(names) >= 20


@pytest.mark.parametrize(("name", "fn"), RECORDERS, ids=[n for n, _ in RECORDERS])
def test_recorder_swallows_prometheus_errors_and_logs_debug(
    name: str, fn: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(metrics.settings, "metrics_enabled", True)
    for attr, value in list(vars(metrics).items()):
        if type(value).__module__.startswith("prometheus_client"):
            monkeypatch.setattr(metrics, attr, _ExplodingMetric())
    recorder = _RecordingLogger()
    monkeypatch.setattr(metrics, "logger", recorder)
    fn(**_fill_args(fn))
    assert recorder.debug_calls, f"{name} did not log the swallowed failure"
    message, exc = recorder.debug_calls[-1][0], recorder.debug_calls[-1][1]
    assert message.startswith(f"metrics.{name}_failed")
    assert exc is _BOOM


@pytest.mark.parametrize(("name", "fn"), RECORDERS, ids=[n for n, _ in RECORDERS])
def test_recorder_is_noop_when_metrics_disabled(
    name: str, fn: Callable[..., Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(metrics.settings, "metrics_enabled", False)
    for attr, value in list(vars(metrics).items()):
        if type(value).__module__.startswith("prometheus_client"):
            monkeypatch.setattr(metrics, attr, _ExplodingMetric())
    recorder = _RecordingLogger()
    monkeypatch.setattr(metrics, "logger", recorder)
    fn(**_fill_args(fn))
    assert recorder.debug_calls == []
