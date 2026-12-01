"""Release workflow: the staging-only, break-glass skip of the quality gate.

A manual staging run may deploy without the quality gate (for example while the CI
token is replaced). A push to main and every production path keep the gate, and staging
still needs every other gate to succeed.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml

RELEASE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
MANUAL_STAGING = (
    "github.event_name == 'workflow_dispatch' && github.event.inputs.target == 'staging'"
)
OTHER_GATES = (
    "build-images",
    "integration-smoke",
    "scan-images",
    "e2e-integration",
    "quality-gate-smoke",
)


def _workflow() -> dict[Any, Any]:
    loaded = yaml.safe_load(RELEASE.read_text())
    assert isinstance(loaded, dict)
    return loaded


def _condition(job: str) -> str:
    return " ".join(str(_workflow()["jobs"][job]["if"]).split())


def test_skip_input_is_an_opt_in_boolean() -> None:
    # PyYAML reads the bare ``on`` key as True.
    inputs = _workflow()[True]["workflow_dispatch"]["inputs"]
    skip = inputs["skip_quality_gate"]
    assert skip["type"] == "boolean"
    assert skip["default"] is False
    assert skip["required"] is False


def test_quality_gate_is_skipped_only_by_a_manual_staging_run() -> None:
    condition = _condition("quality-gate")
    assert f"!({MANUAL_STAGING} && inputs.skip_quality_gate)" in condition
    # Push to main still runs the gate.
    assert condition.startswith("(github.ref == 'refs/heads/main'")


def test_deploy_staging_requires_every_other_gate() -> None:
    condition = _condition("deploy-staging")
    assert condition.startswith("!cancelled()")
    for job in OTHER_GATES:
        assert f"needs.{job}.result == 'success'" in condition
    assert set(OTHER_GATES) | {"quality-gate"} <= set(
        _workflow()["jobs"]["deploy-staging"]["needs"]
    )


def test_deploy_staging_accepts_a_skipped_gate_only_when_skipped_on_purpose() -> None:
    condition = _condition("deploy-staging")
    assert "needs.quality-gate.result == 'success' ||" in condition
    assert (
        f"(needs.quality-gate.result == 'skipped' && {MANUAL_STAGING} && inputs.skip_quality_gate)"
        in condition
    )
    # A failed gate is accepted only in advisory mode (see the advisory tests below).
    assert condition.count("needs.quality-gate.result == 'failure'") == 1


def test_a_failed_gate_blocks_staging_unless_advisory_mode_is_on() -> None:
    condition = _condition("deploy-staging")
    assert (
        "(needs.quality-gate.result == 'failure' && vars.QUALITY_GATE_ADVISORY == 'true')"
        in condition
    )


def test_advisory_mode_is_read_only_by_deploy_staging() -> None:
    readers = {
        name
        for name, job in _workflow()["jobs"].items()
        if "QUALITY_GATE_ADVISORY" in yaml.safe_dump(job)
    }
    assert readers == {"deploy-staging"}


def test_an_advisory_failure_is_reported_in_the_run() -> None:
    steps = {step["name"]: step for step in _workflow()["jobs"]["deploy-staging"]["steps"]}
    step = steps["Record an advisory quality gate failure"]
    assert step["if"] == "needs.quality-gate.result == 'failure'"
    assert "::warning title=Quality gate failed (advisory)::" in step["run"]
    assert "GITHUB_STEP_SUMMARY" in step["run"]


def test_the_skip_is_reported_in_the_run() -> None:
    steps = _workflow()["jobs"]["deploy-staging"]["steps"]
    first = steps[0]
    assert first["name"] == "Record a skipped quality gate"
    assert first["if"] == "needs.quality-gate.result == 'skipped'"
    assert "::warning title=Quality gate skipped::" in first["run"]
    assert "GITHUB_STEP_SUMMARY" in first["run"]


def test_no_other_job_reads_the_skip_input() -> None:
    readers = {
        name
        for name, job in _workflow()["jobs"].items()
        if re.search(r"skip_quality_gate", yaml.safe_dump(job))
    }
    assert readers == {"quality-gate", "deploy-staging"}
