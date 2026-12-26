#!/usr/bin/env python3
"""Accuracy evaluation CI runner — F302.

Triggers an evaluation run against a published evaluation set, waits for
completion, gates the result against a quality gate, and writes a combined
JSON report and JUnit XML artifact.

Calls, relative to RUDIX_API_BASE_URL:
  POST /evaluations/run                       start a run of ACCURACY_EVAL_SET_ID
  GET  /evaluations/runs/{evaluation_run_id}  poll until completed or failed
  POST /quality-gates/{QUALITY_GATE_ID}/runs  gate the completed run
  GET  /quality-gates/runs/{gate_run_id}/report

The token needs the ``evaluations:run`` scope (start and poll the run) and the
``quality_gates:run`` scope (trigger the gate and read its report).

Two modes are supported, and both run the whole evaluation set: the API has no
question limit. The mode labels the run (``config.run_name``) and the reports.
  smoke   — manual quick check; use a small evaluation set to keep it fast
  nightly — scheduled/release run (default for the scheduled workflow)

Required environment variables:
  RUDIX_API_BASE_URL        Base URL of the Rudix API, e.g. https://staging.example.com/api/v1
  RUDIX_API_TOKEN           Bearer token for authentication
  ACCURACY_EVAL_SET_ID      UUID of the published evaluation set to run
  QUALITY_GATE_ID           UUID of the quality gate configuration

Optional:
  EVAL_MODE                 'smoke' (default) or 'nightly'
  QUESTION_LIMIT            Ignored, kept so existing callers do not break (no API support)
  ACCURACY_EVAL_REPORT_PATH Path for combined JSON report (default: artifacts/accuracy-eval-report.json)
  ACCURACY_EVAL_JUNIT_PATH  Path for JUnit XML report (default: artifacts/accuracy-eval-junit.xml)
  QUALITY_GATE_DRY_RUN      Set to '1' to evaluate without blocking (always exits 0)
  EVAL_POLL_INTERVAL_SEC    Seconds between status polls (default: 10)
  EVAL_TIMEOUT_SEC          Max seconds to wait for eval completion (default: 900)
  EVAL_PIPELINE             'chat' (default: every question through the chat pipeline, which
                            reports tokens, calls, repair rate, and cost per question),
                            'legacy', or 'default' (the deployment's EVALUATION_PIPELINE_DEFAULT)
  EVAL_CACHE_MODE           'cold' (default on the API: result caches bypassed) or 'warm'

The report's ``token_metrics`` holds the run's token figures (R12-11); the quality gate
enforces ``tokens_per_question_max``, ``llm_calls_per_question_max``, and the paired cost
rule when the gate configures them.

Agent evaluation (R13-08): point ACCURACY_EVAL_SET_ID at a published ``agent_task`` set
(the nightly workflow does this with AGENT_EVAL_SET_ID and AGENT_QUALITY_GATE_ID). The run
goes through the agent loop whatever EVAL_PIPELINE says, and the report's ``agent_metrics``
holds the run's agent figures; the gate enforces ``agent_task_success_min`` and
``agent_tokens_per_task_max`` when it configures them. Agent runs act for a user, so for
an agent set RUDIX_API_TOKEN must be an API key created by a user who is still an owner or
admin of the organization; a service-account token, or an API key without a creator, makes
every agent run fail in the worker.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

USER_AGENT = "rudix-ci/1.0 (accuracy-eval)"

# Token metrics of the evaluation summary copied into the report (R12-11).
TOKEN_METRIC_KEYS = (
    "tokens_per_question",
    "token_input_count_per_question",
    "token_output_count_per_question",
    "token_cached_count_per_question",
    "llm_calls_per_question",
    "repair_rate",
    "cost_usd_per_question",
    "cache_hit_rates",
)

# Agent-task metrics of the evaluation summary copied into the report (R13-08).
AGENT_METRIC_KEYS = (
    "agent_task_count",
    "agent_task_success_rate",
    "agent_tool_precision",
    "agent_tool_recall",
    "agent_unnecessary_calls_per_task",
    "agent_steps_per_task",
    "agent_tokens_per_task",
    "agent_cost_usd_per_task",
    "agent_groundedness_score",
    "agent_citation_accuracy_score",
    "agent_refusal_accuracy_score",
    "agent_runtime_engines",
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _env(name: str, required: bool = False, default: str = "") -> str:
    value = os.getenv(name, default).strip()
    if required and not value:
        _die(f"Required environment variable {name!r} is not set.")
    return value


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        _die(f"Environment variable {name!r} must be an integer, got {raw!r}")
        raise  # unreachable but satisfies type checker


def _api_token() -> str:
    """Read RUDIX_API_TOKEN, tolerating a pasted ``Bearer`` prefix or quotes.

    Fails before any request when the value is not a Rudix token, without printing it.
    """
    token = _env("RUDIX_API_TOKEN", required=True).strip().strip("'\"").strip()
    if token[:7].lower() == "bearer ":
        token = token[7:].strip()
    if token.startswith(("svc_", "rudix_")) or token.count(".") == 2:
        return token
    _die(
        "RUDIX_API_TOKEN is not a Rudix API token. Store the raw service-account token "
        "(svc_...) without a 'Bearer ' prefix or quotes; see "
        "docs/14_GITHUB_ACTIONS_CI_CD_PIPELINE.md, 'Evaluation and quality gates'."
    )
    raise AssertionError("unreachable")  # _die exits


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "")
    return raw.strip().lower() in {"1", "true", "yes", "on"} if raw.strip() else default


def _die(message: str) -> None:
    print(f"[accuracy-eval] ERROR: {message}", file=sys.stderr)
    sys.exit(1)


def _info(message: str) -> None:
    print(f"[accuracy-eval] {message}")


def _api_request(
    url: str,
    *,
    token: str,
    method: str = "GET",
    body: dict | None = None,
    timeout: int = 60,
) -> dict:
    data: bytes | None = None
    if body is not None:
        data = json.dumps(body).encode()

    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            # Cloudflare blocks the default Python-urllib User-Agent (error 1010).
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read())
    except urllib.error.HTTPError as exc:
        body_text = exc.read().decode(errors="replace")
        _die(f"API request failed ({exc.code}): {url}\n{body_text}")
    except urllib.error.URLError as exc:
        _die(f"API connection error: {url}\n{exc.reason}")


# ---------------------------------------------------------------------------
# Artifact writers
# ---------------------------------------------------------------------------


def _write_json(report: dict, report_path: Path) -> None:
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, indent=2, default=str))
    _info(f"JSON report written to {report_path}")


def _write_junit_xml(report: dict, xml_path: Path) -> None:
    """Generate a JUnit-compatible XML from the gate report for CI consumers."""
    xml_path.parent.mkdir(parents=True, exist_ok=True)

    gate_name = report.get("quality_gate_name", "Accuracy Gate")
    verdict = report.get("verdict", "unknown")
    total = report.get("total_checks", 0)
    failures = report.get("fail_count", 0)
    eval_mode = report.get("eval_mode", "unknown")

    suite = ET.Element(
        "testsuite",
        {
            "name": f"Accuracy Eval Gate — {eval_mode} ({gate_name})",
            "tests": str(total),
            "failures": str(failures),
            "errors": "0",
            "time": "0",
        },
    )

    for check in report.get("passed_checks", []):
        tc = ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "accuracy_gate",
                "name": check.get("label", check.get("metric", "check")),
                "time": "0",
            },
        )
        actual = check.get("actual")
        threshold = check.get("threshold")
        ET.SubElement(tc, "system-out").text = f"PASS  actual={actual}  threshold={threshold}"

    for check in report.get("failed_checks", []):
        tc = ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "accuracy_gate",
                "name": check.get("label", check.get("metric", "check")),
                "time": "0",
            },
        )
        detail = (
            check.get("detail")
            or f"actual={check.get('actual')} threshold={check.get('threshold')}"
        )
        ET.SubElement(
            tc, "failure", {"message": detail, "type": "AccuracyRegression"}
        ).text = detail

    token_metrics = report.get("token_metrics")
    if token_metrics:
        tc_tokens = ET.SubElement(
            suite,
            "testcase",
            {"classname": "accuracy_gate", "name": "Token Metrics", "time": "0"},
        )
        ET.SubElement(tc_tokens, "system-out").text = "\n".join(
            f"  {key}={value}" for key, value in token_metrics.items()
        )

    agent_metrics = report.get("agent_metrics")
    if agent_metrics:
        tc_agent = ET.SubElement(
            suite,
            "testcase",
            {"classname": "accuracy_gate", "name": "Agent Metrics", "time": "0"},
        )
        ET.SubElement(tc_agent, "system-out").text = "\n".join(
            f"  {key}={value}" for key, value in agent_metrics.items()
        )

    # Baseline comparison as informational system-out on a summary case
    baseline = report.get("baseline_comparison")
    if baseline:
        tc_summary = ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "accuracy_gate",
                "name": "Baseline Comparison Summary",
                "time": "0",
            },
        )
        lines = []
        for d in baseline:
            status = "REGRESSED" if d.get("regressed") else "ok"
            lines.append(
                f"  [{status}] {d.get('label')}: "
                f"baseline={d.get('baseline')}  current={d.get('current')}  "
                f"delta={d.get('delta')}"
            )
        ET.SubElement(tc_summary, "system-out").text = "\n".join(lines)

    if verdict == "overridden":
        reason = report.get("override_reason") or ""
        tc_override = ET.SubElement(
            suite,
            "testcase",
            {
                "classname": "accuracy_gate",
                "name": "Override",
                "time": "0",
            },
        )
        ET.SubElement(tc_override, "system-out").text = f"Gate overridden: {reason}"

    tree = ET.ElementTree(suite)
    ET.indent(tree, space="  ")
    xml_path.write_bytes(ET.tostring(suite, encoding="unicode").encode())
    _info(f"JUnit XML written to {xml_path}")


# ---------------------------------------------------------------------------
# Summary printer
# ---------------------------------------------------------------------------


def _print_summary(report: dict) -> None:
    _info(f"Gate:         {report.get('quality_gate_name', 'unknown')}")
    _info(f"Eval mode:    {report.get('eval_mode', 'unknown')}")
    _info(f"Eval run:     {report.get('evaluation_run_id', '(none)')}")
    _info(f"Verdict:      {report.get('verdict', 'unknown').upper()}")
    _info(
        f"Checks:       {report.get('pass_count', 0)} passed, "
        f"{report.get('fail_count', 0)} failed "
        f"({report.get('total_checks', 0)} total)"
    )

    for check in report.get("failed_checks", []):
        actual = check.get("actual")
        threshold = check.get("threshold")
        actual_str = f"{actual:.4f}" if isinstance(actual, float) else str(actual)
        threshold_str = f"{threshold:.4f}" if isinstance(threshold, float) else str(threshold)
        _info(f"  ✗ {check.get('label')}: actual={actual_str} threshold={threshold_str}")

    for check in report.get("passed_checks", []):
        actual = check.get("actual")
        actual_str = f"{actual:.4f}" if isinstance(actual, float) else str(actual)
        _info(f"  ✓ {check.get('label')}: actual={actual_str}")

    token_metrics = report.get("token_metrics")
    if token_metrics:
        _info("Token metrics:")
        for key, value in token_metrics.items():
            _info(f"  {key}: {value}")

    agent_metrics = report.get("agent_metrics")
    if agent_metrics:
        _info("Agent metrics:")
        for key, value in agent_metrics.items():
            _info(f"  {key}: {value}")

    baseline = report.get("baseline_comparison")
    if baseline:
        _info("Baseline comparison:")
        for d in baseline:
            status = "↓ REGRESSED" if d.get("regressed") else "→"
            _info(
                f"  {status} {d.get('label')}: "
                f"baseline={d.get('baseline')}  current={d.get('current')}  "
                f"delta={d.get('delta')}"
            )

    if report.get("override_reason"):
        _info(f"Override: {report['override_reason']}")


# ---------------------------------------------------------------------------
# Evaluation run lifecycle
# ---------------------------------------------------------------------------


def build_run_name(eval_mode: str) -> str:
    """Name the run after the mode, plus the GitHub Actions run id when there is one."""
    name = f"CI accuracy eval ({eval_mode})"
    github_run_id = os.getenv("GITHUB_RUN_ID", "").strip()
    if github_run_id:
        name = f"{name} #{github_run_id}"
    return name[:120]


def build_run_config(eval_mode: str) -> dict:
    """The run config: its name, and the pipeline and cache mode (R12-11)."""
    config: dict = {"run_name": build_run_name(eval_mode)}
    pipeline = _env("EVAL_PIPELINE", default="chat").lower()
    if pipeline not in {"chat", "legacy", "default"}:
        _die(f"EVAL_PIPELINE must be 'chat', 'legacy', or 'default', got {pipeline!r}")
    if pipeline != "default":
        config["pipeline"] = pipeline
    cache_mode = _env("EVAL_CACHE_MODE").lower()
    if cache_mode:
        if cache_mode not in {"cold", "warm"}:
            _die(f"EVAL_CACHE_MODE must be 'cold' or 'warm', got {cache_mode!r}")
        config["cache_mode"] = cache_mode
    return config


def _summary_metrics(run: dict, keys: tuple[str, ...]) -> dict:
    summary = run.get("summary")
    if not isinstance(summary, dict):
        return {}
    return {key: summary[key] for key in keys if summary.get(key) is not None}


def token_metrics(run: dict) -> dict:
    """The token figures of a completed run's summary (empty for a legacy run)."""
    return _summary_metrics(run, TOKEN_METRIC_KEYS)


def agent_metrics(run: dict) -> dict:
    """The agent figures of a completed ``agent_task`` run (empty for other runs)."""
    return _summary_metrics(run, AGENT_METRIC_KEYS)


def _trigger_eval_run(
    api_base: str,
    token: str,
    eval_set_id: str,
    eval_mode: str,
) -> str:
    """Start an evaluation run (``POST /evaluations/run``) and return its id."""
    body = {
        "evaluation_set_id": eval_set_id,
        "config": build_run_config(eval_mode),
    }
    url = f"{api_base}/evaluations/run"
    _info(f"Triggering {eval_mode} evaluation run on set {eval_set_id}...")
    resp = _api_request(url, token=token, method="POST", body=body)
    run_id = resp.get("evaluation_run_id")
    if not run_id:
        _die(f"API response missing evaluation_run_id: {resp}")
    _info(f"Evaluation run started: {run_id}")
    return str(run_id)


def _wait_for_eval_run(
    api_base: str,
    token: str,
    run_id: str,
    poll_interval: int,
    timeout_sec: int,
) -> dict:
    """Poll ``GET /evaluations/runs/{id}`` until the run ends. Returns a usable run.

    ``outcome`` decides when the server sends it; older servers only send ``status``.
    """
    # limit=1: only the status is needed, not the per-question results.
    url = f"{api_base}/evaluations/runs/{run_id}?limit=1"
    deadline = time.monotonic() + timeout_sec
    while True:
        run = _api_request(url, token=token)
        status = run.get("status", "unknown")
        _info(f"Eval run status: {status}")
        if status in {"completed", "failed", "cancelled"}:
            outcome = run.get("outcome") or status
            if outcome not in {"completed", "passed", "completed_with_errors"}:
                _die(
                    f"Evaluation run {run_id} ended {outcome}: "
                    f"{run.get('failure_reason') or run.get('error_code') or 'no details'}"
                )
            if outcome == "completed_with_errors":
                _info("WARNING: some questions errored; the gate judges the scored ones only.")
            return run
        if time.monotonic() >= deadline:
            _die(
                f"Timed out after {timeout_sec}s waiting for evaluation run {run_id}. "
                f"Last status: {status}"
            )
        time.sleep(poll_interval)


def _question_count(run: dict) -> object:
    results = run.get("results")
    if isinstance(results, dict) and "total" in results:
        return results["total"]
    return "?"


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------


def main() -> None:
    api_base = _env("RUDIX_API_BASE_URL", required=True).rstrip("/")
    token = _api_token()
    eval_set_id = _env("ACCURACY_EVAL_SET_ID", required=True)
    gate_id = _env("QUALITY_GATE_ID", required=True)
    eval_mode = _env("EVAL_MODE", default="smoke").lower()
    if eval_mode not in {"smoke", "nightly"}:
        _die(f"EVAL_MODE must be 'smoke' or 'nightly', got {eval_mode!r}")

    question_limit_note = bool(_env("QUESTION_LIMIT")) and eval_mode == "smoke"

    report_path = Path(
        _env("ACCURACY_EVAL_REPORT_PATH", default="artifacts/accuracy-eval-report.json")
    )
    junit_path = Path(_env("ACCURACY_EVAL_JUNIT_PATH", default="artifacts/accuracy-eval-junit.xml"))
    dry_run = _env_bool("QUALITY_GATE_DRY_RUN")
    poll_interval = _env_int("EVAL_POLL_INTERVAL_SEC", default=10)
    timeout_sec = _env_int("EVAL_TIMEOUT_SEC", default=900)

    _info(f"Eval mode:     {eval_mode}")
    _info(f"Eval set:      {eval_set_id}")
    _info(f"Gate:          {gate_id}")
    if question_limit_note:
        _info(
            "QUESTION_LIMIT is ignored: the API has no question limit, so smoke runs the "
            "whole evaluation set. Point ACCURACY_EVAL_SET_ID at a small set for a fast smoke."
        )
    _info(f"Dry run:       {dry_run}")

    # Step 1 — trigger evaluation run
    run_id = _trigger_eval_run(api_base, token, eval_set_id, eval_mode)

    # Step 2 — wait for completion
    eval_run = _wait_for_eval_run(api_base, token, run_id, poll_interval, timeout_sec)
    _info(f"Evaluation run completed. Questions evaluated: {_question_count(eval_run)}")

    # Step 3 — trigger quality gate against the completed run
    gate_run_url = f"{api_base}/quality-gates/{gate_id}/runs"
    _info("Triggering quality gate check...")
    gate_run = _api_request(
        gate_run_url,
        token=token,
        method="POST",
        body={"evaluation_run_id": run_id},
    )
    gate_run_id = gate_run.get("gate_run_id")
    if not gate_run_id:
        _die(f"API response missing gate_run_id: {gate_run}")
    _info(f"Gate run ID:   {gate_run_id}")

    # Step 4 — fetch the full report
    report_url = f"{api_base}/quality-gates/runs/{gate_run_id}/report"
    report = _api_request(report_url, token=token)
    report["eval_mode"] = eval_mode
    report["token_metrics"] = token_metrics(eval_run)
    report["agent_metrics"] = agent_metrics(eval_run)

    # Step 5 — write artifacts
    _write_json(report, report_path)
    _write_junit_xml(report, junit_path)
    _print_summary(report)

    verdict = report.get("verdict", "failed")
    ci_exit_code = report.get("ci_exit_code", 1)

    if dry_run:
        _info(f"Dry run mode — ignoring verdict ({verdict.upper()}), exiting 0.")
        sys.exit(0)

    if ci_exit_code != 0:
        _info(f"Accuracy gate FAILED — blocking deploy. Reports: {report_path}, {junit_path}")
        sys.exit(1)

    _info(f"Accuracy gate PASSED ({verdict.upper()}).")
    sys.exit(0)


if __name__ == "__main__":
    main()
