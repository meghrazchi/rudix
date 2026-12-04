"""Coverage round 2: satellite metrics modules never let a Prometheus failure escape."""

from __future__ import annotations

import importlib
import inspect
import typing
from collections.abc import Callable
from types import ModuleType
from typing import Any

import pytest

from app.core.tracing_propagation import _host_of

_MODULES = (
    "app.core.metrics_workers",
    "app.core.metrics_realtime",
    "app.core.metrics_auth",
    "app.core.metrics_auth_session",
    "app.core.metrics_billing",
)
_BOOM = RuntimeError("prometheus exploded")


class _ExplodingMetric:
    def _boom(self, *_a: Any, **_k: Any) -> Any:
        raise _BOOM

    labels = inc = dec = set = observe = _boom


class _RecordingLogger:
    def __init__(self) -> None:
        self.debug_calls: list[tuple[Any, ...]] = []

    def debug(self, *args: Any, **_kwargs: Any) -> None:
        self.debug_calls.append(args)


def _functions() -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for module_name in _MODULES:
        module = importlib.import_module(module_name)
        for name, fn in vars(module).items():
            if not inspect.isfunction(fn) or fn.__module__ != module_name:
                continue
            source = inspect.getsource(fn)
            if "logger.debug(" in source:
                out.append((module_name, name))
    return out


def _fill_args(fn: Callable[..., Any], module: ModuleType) -> dict[str, Any]:
    hints = typing.get_type_hints(fn, vars(module))
    kwargs: dict[str, Any] = {}
    for pname, param in inspect.signature(fn).parameters.items():
        hint = hints.get(pname, str)
        flat = {hint, *typing.get_args(hint)} - {type(None)}
        is_metric = isinstance(hint, type) and hint.__module__.startswith("prometheus_client")
        if pname == "counter" or is_metric:
            kwargs[pname] = _ExplodingMetric()
        elif typing.get_origin(hint) is typing.Literal:
            kwargs[pname] = typing.get_args(hint)[0]
        elif typing.get_origin(hint) is not None and hasattr(hint, "__getitem__"):
            origin = typing.get_origin(hint)
            kwargs[pname] = {"stage": 1.0} if origin and "Mapping" in str(origin) else "x"
        elif bool in flat:
            kwargs[pname] = True
        elif int in flat:
            kwargs[pname] = 1
        elif float in flat:
            kwargs[pname] = 1.0
        elif param.default is not inspect.Parameter.empty:
            kwargs[pname] = param.default
        else:
            kwargs[pname] = "x"
    return kwargs


FUNCTIONS = _functions()


def _arrange(module: ModuleType, monkeypatch: pytest.MonkeyPatch, *, enabled: bool) -> Any:
    monkeypatch.setattr(module, "is_metrics_enabled", lambda: enabled)
    for attr, value in list(vars(module).items()):
        if type(value).__module__.startswith("prometheus_client"):
            monkeypatch.setattr(module, attr, _ExplodingMetric())
    recorder = _RecordingLogger()
    monkeypatch.setattr(module, "logger", recorder)
    return recorder


def test_function_discovery_covers_every_module() -> None:
    assert {module for module, _name in FUNCTIONS} == set(_MODULES)


@pytest.mark.parametrize(("module_name", "name"), FUNCTIONS, ids=[f"{m}.{n}" for m, n in FUNCTIONS])
def test_failure_is_logged_at_debug_and_not_raised(
    module_name: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = importlib.import_module(module_name)
    fn = getattr(module, name)
    kwargs = _fill_args(fn, module)
    recorder = _arrange(module, monkeypatch, enabled=True)
    fn(**kwargs)
    assert recorder.debug_calls, f"{name} swallowed the failure without logging it"
    assert recorder.debug_calls[-1][0].startswith("metrics.")
    assert recorder.debug_calls[-1][1] is _BOOM


@pytest.mark.parametrize(("module_name", "name"), FUNCTIONS, ids=[f"{m}.{n}" for m, n in FUNCTIONS])
def test_disabled_metrics_do_not_touch_prometheus(
    module_name: str, name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = importlib.import_module(module_name)
    fn = getattr(module, name)
    kwargs = _fill_args(fn, module)
    recorder = _arrange(module, monkeypatch, enabled=False)
    fn(**kwargs)
    assert recorder.debug_calls == []


def test_counter_helpers_without_try_block_respect_the_flag(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    module = importlib.import_module("app.core.metrics_realtime")
    _arrange(module, monkeypatch, enabled=False)
    module.record_realtime_reconnect()
    module.realtime_connection_opened()
    module.realtime_connection_closed()
    _arrange(module, monkeypatch, enabled=True)
    with pytest.raises(RuntimeError, match="prometheus exploded"):
        module.record_realtime_reconnect()


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("   ", None),
        ("", None),
        ("https://API.Example.com:8443/path", "api.example.com"),
        ("example.org:9000", "example.org"),
        ("http://", None),
    ],
)
def test_host_of_normalises_or_rejects(value: Any, expected: str | None) -> None:
    assert _host_of(value) == expected
