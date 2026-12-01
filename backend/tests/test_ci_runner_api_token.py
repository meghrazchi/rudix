"""RUDIX_API_TOKEN handling in the CI evaluation runners (quality gate, accuracy eval)."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "ci" / "scripts"
RUNNERS = ["quality_gate_runner", "accuracy_eval_runner"]


def _load(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(f"{name}_token_test", SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize(
    ("stored", "expected"),
    [
        ("svc_abc123", "svc_abc123"),
        ("  svc_abc123\n", "svc_abc123"),
        ("Bearer svc_abc123", "svc_abc123"),
        ("bearer  rudix_key", "rudix_key"),
        ('"svc_abc123"', "svc_abc123"),
        ("'Bearer svc_abc123'", "svc_abc123"),
        ("aaa.bbb.ccc", "aaa.bbb.ccc"),
    ],
)
def test_token_is_normalised(
    runner: str, stored: str, expected: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("RUDIX_API_TOKEN", stored)
    assert _load(runner)._api_token() == expected


@pytest.mark.parametrize("runner", RUNNERS)
@pytest.mark.parametrize("stored", ["not-a-token", "Bearer", "svc", "a.b"])
def test_unusable_token_fails_without_printing_it(
    runner: str, stored: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("RUDIX_API_TOKEN", stored)
    with pytest.raises(SystemExit) as exc:
        _load(runner)._api_token()
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "RUDIX_API_TOKEN is not a Rudix API token" in err
    assert "svc_" in err
    if stored not in {"Bearer", "svc"}:
        assert stored not in err
