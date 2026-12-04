"""Rollout gates of the docproc engines and their Prometheus reader (1.5.0, R15-08)."""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import httpx
import pytest

from app.workers.ingestion.docproc_rollout import (
    DEFAULT_MISMATCH_RATES,
    ROLLOUT_ORDER,
    GateThresholds,
    IngestWindow,
    StageWindow,
    Target,
    check_order,
    evaluate,
    mismatch_limit,
    passed,
)
from app.workers.ingestion.engines import EngineStage
from scripts import docproc_rollout_gate as cli

_REAL_CLIENT = httpx.Client
ALL_RUST = {stage: "rust" for stage in ROLLOUT_ORDER}
QUIET = IngestWindow(completed=990, failed=10)


def _names(results: list[Any]) -> dict[str, bool]:
    return {r.name: r.passed for r in results}


def _shadow(match: float, mismatch: float = 0, failed: float = 0) -> StageWindow:
    outcomes = {"match": match, "mismatch": mismatch, "timeout": failed}
    return StageWindow.from_outcomes(shadow=outcomes, rust_served=0, fallbacks=0, permanent=0)


def test_order_is_ocr_pdf_chunk_clean() -> None:
    assert [s.value for s in ROLLOUT_ORDER] == ["ocr", "pdf", "chunk", "clean"]
    assert set(ROLLOUT_ORDER) == set(EngineStage)


def test_the_first_stage_has_no_predecessor() -> None:
    assert check_order(EngineStage.ocr, {}).passed


def test_a_later_stage_needs_every_earlier_stage_on_rust() -> None:
    engines = {EngineStage.ocr: "rust", EngineStage.pdf: "shadow"}
    result = check_order(EngineStage.clean, engines)
    assert not result.passed
    assert "pdf" in result.detail and "chunk" in result.detail and "ocr" not in result.detail
    assert check_order(EngineStage.chunk, {**engines, EngineStage.pdf: "rust"}).passed


def test_shadow_gates_pass_with_clean_parity() -> None:
    results = evaluate(
        EngineStage.chunk,
        Target.shadow,
        engines=ALL_RUST,
        window=_shadow(match=500),
        current=QUIET,
        previous=QUIET,
    )
    assert passed(results)
    assert _names(results) == {
        "order": True,
        "samples": True,
        "parity": True,
        "fallback": True,
        "failures": True,
    }


def test_one_mismatch_blocks_an_exact_stage_but_not_ocr_below_its_limit() -> None:
    window = _shadow(match=499, mismatch=1)
    exact = evaluate(
        EngineStage.chunk,
        Target.shadow,
        engines=ALL_RUST,
        window=window,
        current=QUIET,
        previous=QUIET,
    )
    assert _names(exact)["parity"] is False
    ocr = evaluate(
        EngineStage.ocr,
        Target.shadow,
        engines={},
        window=window,
        current=QUIET,
        previous=QUIET,
    )
    assert passed(ocr)
    assert (
        mismatch_limit(EngineStage.ocr, GateThresholds()) == DEFAULT_MISMATCH_RATES[EngineStage.ocr]
    )
    assert mismatch_limit(EngineStage.ocr, GateThresholds(max_mismatch_rate=0.0)) == 0.0


def test_too_few_samples_or_no_comparisons_fail() -> None:
    few = evaluate(
        EngineStage.ocr,
        Target.shadow,
        engines={},
        window=_shadow(match=10),
        current=QUIET,
        previous=QUIET,
    )
    assert _names(few)["samples"] is False
    only_failures = evaluate(
        EngineStage.ocr,
        Target.shadow,
        engines={},
        window=_shadow(match=0, failed=300),
        current=QUIET,
        previous=QUIET,
    )
    names = _names(only_failures)
    assert names["parity"] is False and names["fallback"] is False


def test_shadow_calls_that_failed_count_as_fallbacks() -> None:
    window = _shadow(match=900, failed=100)
    assert window.shadow_failed == 100 and window.shadow_runs == 1000
    results = evaluate(
        EngineStage.ocr,
        Target.shadow,
        engines={},
        window=window,
        current=QUIET,
        previous=QUIET,
        thresholds=GateThresholds(max_fallback_rate=0.2),
    )
    assert _names(results)["fallback"] is True


def test_rust_soak_counts_fallbacks_but_not_permanent_errors() -> None:
    window = StageWindow(rust_served=940, fallbacks=40, permanent=20)
    assert window.rust_runs == 1000
    results = evaluate(
        EngineStage.pdf,
        Target.rust,
        engines={EngineStage.ocr: "rust"},
        window=window,
        current=QUIET,
        previous=QUIET,
    )
    names = _names(results)
    assert "parity" not in names
    assert names["fallback"] is True  # 40 / 1000 = 0.04 <= 0.05
    many = StageWindow(rust_served=800, fallbacks=200)
    again = evaluate(
        EngineStage.pdf,
        Target.rust,
        engines={EngineStage.ocr: "rust"},
        window=many,
        current=QUIET,
        previous=QUIET,
    )
    assert _names(again)["fallback"] is False


def test_a_rise_in_failed_stage_runs_fails_the_gate() -> None:
    worse = IngestWindow(completed=900, failed=100)
    results = evaluate(
        EngineStage.ocr,
        Target.shadow,
        engines={},
        window=_shadow(match=500),
        current=worse,
        previous=QUIET,
    )
    assert _names(results)["failures"] is False
    assert not passed(results)
    empty = IngestWindow()
    assert empty.failure_rate == 0.0 and empty.runs == 0


# --- the Prometheus reader ---------------------------------------------------------------


def _vector(*samples: tuple[dict[str, str], float]) -> dict[str, Any]:
    result = [{"metric": m, "value": [0, str(v)]} for m, v in samples]
    return {"status": "success", "data": {"resultType": "vector", "result": result}}


def _handler(
    shadow: dict[str, float], seen: list[str] | None = None, status: str = "success"
) -> Callable[[httpx.Request], httpx.Response]:
    def handler(request: httpx.Request) -> httpx.Response:
        query = request.url.params["query"]
        if seen is not None:
            seen.append(query)
        if status != "success":
            return httpx.Response(200, json={"status": status})
        if "rudix_docproc_shadow_total" in query:
            return httpx.Response(
                200, json=_vector(*[({"outcome": k}, v) for k, v in shadow.items()])
            )
        if "rudix_ingest_stage_seconds_count" in query:
            failed = 30 if "offset" not in query else 10
            return httpx.Response(
                200,
                json=_vector(({"outcome": "completed"}, 970), ({"outcome": "failed"}, failed)),
            )
        return httpx.Response(200, json=_vector())

    return handler


def _prometheus(
    shadow: dict[str, float], seen: list[str] | None = None, status: str = "success"
) -> httpx.Client:
    return _REAL_CLIENT(transport=httpx.MockTransport(_handler(shadow, seen, status)))


def test_collect_builds_scoped_queries_and_reads_counts() -> None:
    seen: list[str] = []
    client = _prometheus({"match": 400, "mismatch": 5, "timeout": 2}, seen)
    window, current, previous = cli.collect(
        client, "http://prom:9090/", EngineStage.chunk, "24h", 'namespace="rudix-staging"'
    )
    assert (window.shadow_match, window.shadow_mismatch, window.shadow_failed) == (400, 5, 2)
    assert current.failed == 30 and previous.failed == 10
    shadow_query = next(q for q in seen if "rudix_docproc_shadow_total" in q)
    assert shadow_query == (
        'sum by (outcome) (increase(rudix_docproc_shadow_total{stage="chunk",'
        'namespace="rudix-staging"}[24h]))'
    )
    assert any("[24h] offset 24h" in q for q in seen)


@pytest.mark.parametrize(
    ("window", "matchers"),
    [("24", ""), ("1h; drop", ""), ("0h", ""), ("24h", "namespace=rudix"), ("24h", 'a="b"}{')],
)
def test_collect_refuses_values_that_cannot_go_into_a_query(window: str, matchers: str) -> None:
    client = _prometheus({})
    with pytest.raises(cli.GateInputError):
        cli.collect(client, "http://prom", EngineStage.ocr, window, matchers)


def test_main_prints_gates_and_exits_zero_when_all_pass(capsys: pytest.CaptureFixture[str]) -> None:
    client = _prometheus({"match": 600})
    code = cli.main(
        [
            "--prometheus-url",
            "http://prom:9090",
            "--stage",
            "ocr",
            "--target",
            "shadow",
            "--max-failure-increase",
            "0.05",
        ],
        client,
    )
    out = capsys.readouterr().out
    assert code == 0, out
    assert "[pass] parity" in out and "all gates pass" in out


def test_main_exits_one_when_a_gate_fails(capsys: pytest.CaptureFixture[str]) -> None:
    client = _prometheus({"match": 100, "mismatch": 100})
    code = cli.main(
        ["--prometheus-url", "http://p", "--stage", "chunk", "--target", "shadow"], client
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "[FAIL] order" in out and "[FAIL] parity" in out
    assert "at least one gate failed" in out


def test_main_accepts_engines_and_overrides(capsys: pytest.CaptureFixture[str]) -> None:
    client = _prometheus({"match": 600})
    code = cli.main(
        [
            "--prometheus-url",
            "http://p",
            "--stage",
            "pdf",
            "--target",
            "shadow",
            "--engine",
            "ocr=rust",
            "--min-samples",
            "100",
            "--max-mismatch-rate",
            "0.5",
            "--max-fallback-rate",
            "0.5",
            "--max-failure-increase",
            "0.1",
        ],
        client,
    )
    assert code == 0, capsys.readouterr().out


@pytest.mark.parametrize(
    "extra",
    [["--engine", "ocr=turbo"], ["--engine", "nope=rust"], ["--window", "soon"]],
)
def test_main_reports_bad_flags_without_echoing_them(
    extra: list[str], capsys: pytest.CaptureFixture[str]
) -> None:
    code = cli.main(
        ["--prometheus-url", "http://p", "--stage", "ocr", "--target", "shadow", *extra],
        _prometheus({}),
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "cannot evaluate (GateInputError)" in captured.err
    assert "turbo" not in captured.err and "soon" not in captured.err


def test_main_reports_prometheus_errors_without_the_url(
    capsys: pytest.CaptureFixture[str],
) -> None:
    code = cli.main(
        ["--prometheus-url", "http://secret-host", "--stage", "ocr", "--target", "shadow"],
        _prometheus({}, status="error"),
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "RuntimeError" in captured.err
    assert "secret-host" not in captured.err + captured.out


def test_main_reports_http_failures(capsys: pytest.CaptureFixture[str]) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={})

    client = _REAL_CLIENT(transport=httpx.MockTransport(refuse))
    code = cli.main(["--prometheus-url", "http://p", "--stage", "ocr", "--target", "rust"], client)
    assert code == 2
    assert "HTTPStatusError" in capsys.readouterr().err


def test_main_builds_its_own_client_with_the_bearer_token(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    captured: dict[str, Any] = {}

    class FakeClient(_REAL_CLIENT):
        def __init__(self, **kwargs: Any) -> None:
            captured.update(kwargs)
            super().__init__(transport=httpx.MockTransport(_handler({"match": 600})))

    monkeypatch.setattr(cli.httpx, "Client", FakeClient)
    monkeypatch.setenv("PROMETHEUS_BEARER_TOKEN", "tok-123")
    code = cli.main(["--prometheus-url", "http://p", "--stage", "ocr", "--target", "shadow"])
    out = capsys.readouterr()
    assert code in (0, 1)
    assert captured["headers"] == {"Authorization": "Bearer tok-123"}
    assert "tok-123" not in out.out + out.err
    monkeypatch.delenv("PROMETHEUS_BEARER_TOKEN")
    cli.main(["--prometheus-url", "http://p", "--stage", "ocr", "--target", "shadow"])
    assert captured["headers"] == {}


def test_render_is_json_free_plain_text() -> None:
    results = evaluate(
        EngineStage.ocr,
        Target.shadow,
        engines={},
        window=_shadow(match=300),
        current=QUIET,
        previous=QUIET,
    )
    text = cli.render(EngineStage.ocr, Target.shadow, results)
    assert text.splitlines()[0] == "docproc rollout gate: stage ocr, soak on shadow"
    with pytest.raises(json.JSONDecodeError):
        json.loads(text)
