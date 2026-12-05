"""Wiring of the CI evaluation bootstrap into accuracy-eval.yml and quality-gate.yml."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

_WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _job(name: str, job: str) -> dict[str, Any]:
    document = yaml.safe_load((_WORKFLOWS / name).read_text())
    assert isinstance(document, dict)
    result = document["jobs"][job]
    assert isinstance(result, dict)
    return result


def _step(job: dict[str, Any], name: str) -> dict[str, Any]:
    steps = [step for step in job["steps"] if step.get("name") == name]
    assert len(steps) == 1, name
    return steps[0]


def _names(job: dict[str, Any]) -> list[str]:
    return [str(step.get("name")) for step in job["steps"]]


def test_accuracy_eval_bootstraps_before_the_runner() -> None:
    job = _job("accuracy-eval.yml", "run-accuracy-eval")
    names = _names(job)
    bootstrap = _step(job, "Bootstrap evaluation set and quality gate")
    assert bootstrap["id"] == "bootstrap"
    assert bootstrap["run"].strip() == "python3 ci/scripts/eval_bootstrap.py"
    assert names.index("Bootstrap evaluation set and quality gate") < names.index(
        "Run accuracy eval script"
    )
    runner = _step(job, "Run accuracy eval script")
    assert runner["env"] == {
        "ACCURACY_EVAL_SET_ID": "${{ steps.bootstrap.outputs.evaluation_set_id }}",
        "QUALITY_GATE_ID": "${{ steps.bootstrap.outputs.quality_gate_id }}",
    }


def test_accuracy_eval_needs_only_url_and_token() -> None:
    job = _job("accuracy-eval.yml", "run-accuracy-eval")
    validate = _step(job, "Validate accuracy eval inputs")["run"]
    assert "for var_name in RUDIX_API_BASE_URL RUDIX_API_TOKEN; do" in validate
    assert "ACCURACY_EVAL_SET_ID" not in validate
    assert "QUALITY_GATE_ID" not in validate
    env = job["env"]
    # The IDs stay available as optional overrides; names come from repository variables.
    assert env["ACCURACY_EVAL_SET_ID"] == "${{ secrets.ACCURACY_EVAL_SET_ID }}"
    assert env["QUALITY_GATE_ID"] == "${{ secrets.QUALITY_GATE_ID }}"
    assert env["RUDIX_DOCUMENTS_API_TOKEN"] == "${{ secrets.RUDIX_DOCUMENTS_API_TOKEN }}"
    assert env["ACCURACY_EVAL_SET_NAME"] == "${{ vars.ACCURACY_EVAL_SET_NAME }}"
    assert env["QUALITY_GATE_NAME"] == "${{ vars.QUALITY_GATE_NAME }}"


def test_agent_eval_step_is_unchanged() -> None:
    job = _job("accuracy-eval.yml", "run-accuracy-eval")
    agent = _step(job, "Run agent eval script")
    assert agent["if"] == (
        "${{ !cancelled() && env.AGENT_EVAL_SET_ID != '' && env.AGENT_QUALITY_GATE_ID != '' }}"
    )
    assert agent["env"]["ACCURACY_EVAL_SET_ID"] == "${{ env.AGENT_EVAL_SET_ID }}"
    assert agent["env"]["QUALITY_GATE_ID"] == "${{ env.AGENT_QUALITY_GATE_ID }}"
    assert agent["run"].strip() == "python3 ci/scripts/accuracy_eval_runner.py"


def test_quality_gate_resolves_ids_by_name_when_unset() -> None:
    job = _job("quality-gate.yml", "run-quality-gate")
    validate = _step(job, "Validate quality gate inputs")["run"]
    assert 'required="RUDIX_API_BASE_URL RUDIX_API_TOKEN"' in validate
    assert 'echo "resolve=${resolve}" >> "$GITHUB_OUTPUT"' in validate
    # QUALITY_GATE_ALLOW_MISSING_CONFIG keeps its meaning.
    assert 'if [ "${ALLOW_MISSING_CONFIG:-}" = "true" ]; then' in validate
    assert job["env"]["ALLOW_MISSING_CONFIG"] == "${{ vars.QUALITY_GATE_ALLOW_MISSING_CONFIG }}"

    resolve = _step(job, "Resolve evaluation set and quality gate")
    assert resolve["run"].strip() == "python3 ci/scripts/eval_bootstrap.py --resolve-only"
    assert resolve["if"] == (
        "steps.validate.outputs.skip != 'true' && steps.validate.outputs.resolve == 'true'"
    )
    assert resolve["env"]["EVAL_BOOTSTRAP_ALLOW_MISSING"] == "${{ env.ALLOW_MISSING_CONFIG }}"

    runner = _step(job, "Run quality gate script")
    assert runner["if"] == (
        "steps.validate.outputs.skip != 'true' && steps.resolve.outputs.resolved != 'false'"
    )
    assert runner["env"]["QUALITY_GATE_ID"] == (
        "${{ steps.resolve.outputs.quality_gate_id || env.QUALITY_GATE_ID }}"
    )
    assert runner["env"]["ACCURACY_EVAL_SET_ID"] == (
        "${{ steps.resolve.outputs.evaluation_set_id || env.ACCURACY_EVAL_SET_ID }}"
    )
