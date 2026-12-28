"""API calls made by ci/scripts/accuracy_eval_runner.py (nightly accuracy eval).

The runner talks to a deployed Rudix API through urllib; these tests replace
``urllib.request.urlopen`` and ``time.sleep`` and never open a socket. They pin the exact
URLs, methods and bodies so the runner cannot drift from the API again (it used to call
``/evaluation-sets/{id}/runs``, which does not exist, and failed with 404 every night).
"""

from __future__ import annotations

import importlib.util
import io
import json
import urllib.error
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

RUNNER_PATH = Path(__file__).resolve().parents[2] / "ci" / "scripts" / "accuracy_eval_runner.py"
API = "https://staging.example.test/api/v1"
SET_ID = "11111111-1111-1111-1111-111111111111"
GATE_ID = "22222222-2222-2222-2222-222222222222"
RUN_ID = "33333333-3333-3333-3333-333333333333"
GATE_RUN_ID = "44444444-4444-4444-4444-444444444444"
_NO_HEADERS: Any = {}


@pytest.fixture
def runner() -> Iterator[ModuleType]:
    spec = importlib.util.spec_from_file_location("accuracy_eval_runner_under_test", RUNNER_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    yield module


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    monkeypatch.setenv("RUDIX_API_BASE_URL", API + "/")
    monkeypatch.setenv("RUDIX_API_TOKEN", "svc_test_token")
    monkeypatch.setenv("ACCURACY_EVAL_SET_ID", SET_ID)
    monkeypatch.setenv("QUALITY_GATE_ID", GATE_ID)
    monkeypatch.setenv("EVAL_MODE", "nightly")
    monkeypatch.setenv("EVAL_POLL_INTERVAL_SEC", "1")
    monkeypatch.setenv("ACCURACY_EVAL_REPORT_PATH", str(tmp_path / "report.json"))
    monkeypatch.setenv("ACCURACY_EVAL_JUNIT_PATH", str(tmp_path / "junit.xml"))
    for name in (
        "QUESTION_LIMIT",
        "QUALITY_GATE_DRY_RUN",
        "GITHUB_RUN_ID",
        "EVAL_PIPELINE",
        "EVAL_CACHE_MODE",
    ):
        monkeypatch.delenv(name, raising=False)
    return tmp_path


class _Response(io.BytesIO):
    def __enter__(self) -> _Response:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def _report(verdict: str = "passed", exit_code: int = 0) -> dict[str, Any]:
    return {
        "gate_run_id": GATE_RUN_ID,
        "quality_gate_id": GATE_ID,
        "quality_gate_name": "Release gate",
        "verdict": verdict,
        "evaluation_run_id": RUN_ID,
        "total_checks": 1,
        "pass_count": 1 if exit_code == 0 else 0,
        "fail_count": 0 if exit_code == 0 else 1,
        "passed_checks": [] if exit_code else [{"label": "Hit rate", "actual": 0.9}],
        "failed_checks": [{"label": "Hit rate", "actual": 0.1, "threshold": 0.7}]
        if exit_code
        else [],
        "ci_exit_code": exit_code,
    }


class _FakeApi:
    """Answers the four runner calls; ``statuses`` is the sequence of polled run states."""

    def __init__(self, statuses: list[str], report: dict[str, Any] | None = None) -> None:
        self.statuses = list(statuses)
        self.report = report or _report()
        self.requests: list[Any] = []
        self.summary: dict[str, Any] | None = None

    def __call__(self, request: Any, timeout: float = 0) -> _Response:
        self.requests.append(request)
        url = request.full_url
        method = request.get_method()
        if method == "POST" and url == f"{API}/evaluations/run":
            body: dict[str, Any] = {"evaluation_run_id": RUN_ID, "status": "queued"}
        elif method == "GET" and url == f"{API}/evaluations/runs/{RUN_ID}?limit=1":
            status = self.statuses.pop(0)
            body = {
                "evaluation_run_id": RUN_ID,
                "evaluation_set_id": SET_ID,
                "status": status,
                "failure_reason": "All questions failed" if status == "failed" else None,
                "results": {"items": [], "total": 12, "limit": 1, "offset": 0},
                "summary": self.summary if status == "completed" else None,
            }
        elif method == "POST" and url == f"{API}/quality-gates/{GATE_ID}/runs":
            body = {"gate_run_id": GATE_RUN_ID, "verdict": self.report["verdict"]}
        elif method == "GET" and url == f"{API}/quality-gates/runs/{GATE_RUN_ID}/report":
            body = self.report
        else:
            raise urllib.error.HTTPError(url, 404, "Not Found", _NO_HEADERS, io.BytesIO(b"{}"))
        return _Response(json.dumps(body).encode())


def _install(monkeypatch: pytest.MonkeyPatch, runner: ModuleType, api: _FakeApi) -> None:
    monkeypatch.setattr(runner.urllib.request, "urlopen", api)
    monkeypatch.setattr(runner.time, "sleep", lambda _seconds: None)


def _calls(api: _FakeApi) -> list[tuple[str, str, Any]]:
    return [
        (
            request.get_method(),
            request.full_url,
            json.loads(request.data) if request.data is not None else None,
        )
        for request in api.requests
    ]


def test_nightly_run_calls_the_real_endpoints(
    monkeypatch: pytest.MonkeyPatch, runner: ModuleType, env: Path
) -> None:
    api = _FakeApi(["queued", "running", "completed"])
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 0
    assert _calls(api) == [
        (
            "POST",
            f"{API}/evaluations/run",
            {
                "evaluation_set_id": SET_ID,
                "config": {"run_name": "CI accuracy eval (nightly)", "pipeline": "chat"},
            },
        ),
        ("GET", f"{API}/evaluations/runs/{RUN_ID}?limit=1", None),
        ("GET", f"{API}/evaluations/runs/{RUN_ID}?limit=1", None),
        ("GET", f"{API}/evaluations/runs/{RUN_ID}?limit=1", None),
        ("POST", f"{API}/quality-gates/{GATE_ID}/runs", {"evaluation_run_id": RUN_ID}),
        ("GET", f"{API}/quality-gates/runs/{GATE_RUN_ID}/report", None),
    ]
    for request in api.requests:
        assert request.get_header("Authorization") == "Bearer svc_test_token"
        assert request.get_header("User-agent") == runner.USER_AGENT

    report = json.loads((env / "report.json").read_text())
    assert report["eval_mode"] == "nightly"
    assert report["evaluation_run_id"] == RUN_ID
    assert (env / "junit.xml").exists()


def test_smoke_sends_no_fields_the_api_ignores(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("EVAL_MODE", "smoke")
    monkeypatch.setenv("QUESTION_LIMIT", "20")
    monkeypatch.setenv("GITHUB_RUN_ID", "987")
    api = _FakeApi(["completed"])
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 0
    method, url, body = _calls(api)[0]
    assert (method, url) == ("POST", f"{API}/evaluations/run")
    assert body == {
        "evaluation_set_id": SET_ID,
        "config": {"run_name": "CI accuracy eval (smoke) #987", "pipeline": "chat"},
    }
    assert "QUESTION_LIMIT is ignored" in capsys.readouterr().out


def test_failed_gate_exits_1(
    monkeypatch: pytest.MonkeyPatch, runner: ModuleType, env: Path
) -> None:
    api = _FakeApi(["completed"], report=_report(verdict="failed", exit_code=1))
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 1


def test_failed_gate_in_dry_run_exits_0(
    monkeypatch: pytest.MonkeyPatch, runner: ModuleType, env: Path
) -> None:
    monkeypatch.setenv("QUALITY_GATE_DRY_RUN", "1")
    api = _FakeApi(["completed"], report=_report(verdict="failed", exit_code=1))
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 0


def test_failed_run_stops_before_the_gate(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = _FakeApi(["running", "failed"])
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 1
    assert "All questions failed" in capsys.readouterr().err
    assert not any("/quality-gates/" in url for _, url, _ in _calls(api))


def test_poll_timeout_exits_1(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setenv("EVAL_TIMEOUT_SEC", "0")
    api = _FakeApi(["running"])
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 1
    assert "Timed out" in capsys.readouterr().err


def test_api_error_names_status_without_token(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def _forbidden(request: Any, timeout: float = 0) -> _Response:
        raise urllib.error.HTTPError(
            request.full_url,
            403,
            "Forbidden",
            _NO_HEADERS,
            io.BytesIO(b'{"detail":"Token does not have the required scopes"}'),
        )

    monkeypatch.setattr(runner.urllib.request, "urlopen", _forbidden)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert f"(403): {API}/evaluations/run" in err
    assert "svc_test_token" not in err


def test_build_run_name_is_capped(monkeypatch: pytest.MonkeyPatch, runner: ModuleType) -> None:
    monkeypatch.setenv("GITHUB_RUN_ID", "9" * 200)
    assert len(runner.build_run_name("nightly")) == 120


@pytest.mark.parametrize(
    ("pipeline", "cache_mode", "expected"),
    [
        ("legacy", "", {"pipeline": "legacy"}),
        ("default", "warm", {"cache_mode": "warm"}),
        ("CHAT", "cold", {"pipeline": "chat", "cache_mode": "cold"}),
    ],
)
def test_pipeline_and_cache_mode_are_sent(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    pipeline: str,
    cache_mode: str,
    expected: dict[str, str],
) -> None:
    monkeypatch.setenv("EVAL_PIPELINE", pipeline)
    monkeypatch.setenv("EVAL_CACHE_MODE", cache_mode)
    api = _FakeApi(["completed"])
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 0
    body = _calls(api)[0][2]
    assert body["config"] == {"run_name": "CI accuracy eval (nightly)", **expected}


@pytest.mark.parametrize(("name", "value"), [("EVAL_PIPELINE", "fast"), ("EVAL_CACHE_MODE", "hot")])
def test_invalid_pipeline_options_stop_before_any_call(
    monkeypatch: pytest.MonkeyPatch, runner: ModuleType, env: Path, name: str, value: str
) -> None:
    monkeypatch.setenv(name, value)
    api = _FakeApi(["completed"])
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 1
    assert api.requests == []


def test_token_metrics_are_reported(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = _FakeApi(["completed"])
    api.summary = {
        "tokens_per_question": 1800.5,
        "llm_calls_per_question": 3.0,
        "repair_rate": None,
        "faithfulness_score": 0.9,
    }
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 0
    report = json.loads((env / "report.json").read_text())
    assert report["token_metrics"] == {"tokens_per_question": 1800.5, "llm_calls_per_question": 3.0}
    assert "Token Metrics" in (env / "junit.xml").read_text()
    assert "tokens_per_question: 1800.5" in capsys.readouterr().out


def test_token_metrics_of_a_run_without_summary(runner: ModuleType) -> None:
    assert runner.token_metrics({"summary": None}) == {}


def test_agent_metrics_are_reported(
    monkeypatch: pytest.MonkeyPatch,
    runner: ModuleType,
    env: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = _FakeApi(["completed"])
    api.summary = {
        "agent_task_success_rate": 0.9,
        "agent_tokens_per_task": 2400.0,
        "agent_tool_precision": None,
        "faithfulness_score": 0.9,
    }
    _install(monkeypatch, runner, api)

    with pytest.raises(SystemExit) as exc:
        runner.main()

    assert exc.value.code == 0
    report = json.loads((env / "report.json").read_text())
    assert report["agent_metrics"] == {
        "agent_task_success_rate": 0.9,
        "agent_tokens_per_task": 2400.0,
    }
    assert report["token_metrics"] == {}
    assert "Agent Metrics" in (env / "junit.xml").read_text()
    assert "agent_task_success_rate: 0.9" in capsys.readouterr().out
    assert runner.agent_metrics({"summary": None}) == {}


@pytest.mark.parametrize(
    ("payload", "usable"),
    [
        ({"status": "completed"}, True),
        ({"status": "completed", "outcome": "passed"}, True),
        ({"status": "completed", "outcome": "completed_with_errors"}, True),
        ({"status": "completed", "outcome": "budget_exceeded"}, False),
        ({"status": "failed", "outcome": "failed"}, False),
        ({"status": "cancelled", "outcome": "cancelled"}, False),
        ({"status": "cancelled"}, False),
    ],
)
def test_wait_reads_the_outcome_with_a_status_fallback(
    monkeypatch: pytest.MonkeyPatch, runner: ModuleType, payload: dict[str, str], usable: bool
) -> None:
    monkeypatch.setattr(runner, "_api_request", lambda url, **kwargs: dict(payload))
    if usable:
        assert runner._wait_for_eval_run(API, "t", RUN_ID, 0, 60) == payload
    else:
        with pytest.raises(SystemExit):
            runner._wait_for_eval_run(API, "t", RUN_ID, 0, 60)
