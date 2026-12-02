"""Release workflow: remote Terraform state is optional for staging, required for production.

Runs the real shell of the staging steps from release.yml with a stand-in ``terraform``
on PATH, so the checks cover what the runner executes.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

RELEASE = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "release.yml"
BASH = shutil.which("bash")
REQUIRED = {
    "STAGING_SSH_HOST": "staging.example.test",
    "STAGING_SSH_USER": "deploy",
    "STAGING_SSH_PRIVATE_KEY": "key",
    "STAGING_SSH_KNOWN_HOSTS": "staging.example.test ssh-ed25519 AAAAexample",
    "STAGING_APP_PATH": "/srv/rudix",
    "STAGING_ENV_FILE": "ENVIRONMENT=staging",
    "STAGING_ENV_URL": "https://staging.example.test",
    "GHCR_USERNAME": "user",
    "GHCR_TOKEN": "token",
}
REMOTE_STATE = {
    "TF_STATE_BUCKET": "rudix-terraform-state",
    "TF_STATE_REGION": "eu-central-1",
    "TF_STATE_ACCESS_KEY_ID": "id",
    "TF_STATE_SECRET_ACCESS_KEY": "secret",
}

pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


def _steps(job: str) -> dict[str, dict[str, Any]]:
    workflow = yaml.safe_load(RELEASE.read_text())
    return {step["name"]: step for step in workflow["jobs"][job]["steps"] if "name" in step}


def _run(script: str, env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess[str]:
    assert BASH is not None
    return subprocess.run(
        [BASH, "-e", "-c", script],
        env={"PATH": os.environ["PATH"], **env},
        cwd=cwd,
        capture_output=True,
        text=True,
        check=False,
    )


def _validate(env: dict[str, str], tmp_path: Path) -> subprocess.CompletedProcess[str]:
    return _run(_steps("deploy-staging")["Validate staging secrets"]["run"], env, tmp_path)


def _deploy(env: dict[str, str], tmp_path: Path) -> tuple[list[str], Path]:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    calls = tmp_path / "calls.txt"
    fake = fake_bin / "terraform"
    fake.write_text(f'#!/bin/sh\necho "$*" >> "{calls}"\n')
    fake.chmod(0o755)
    workdir = tmp_path / "terraform"
    workdir.mkdir()
    # The step runs in deploy/terraform and calls ../scripts/known_hosts_key.sh.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy(RELEASE.parents[2] / "deploy" / "scripts" / "known_hosts_key.sh", scripts)
    run_env = {
        "RUNNER_TEMP": str(tmp_path),
        "SSH_KNOWN_HOSTS": REQUIRED["STAGING_SSH_KNOWN_HOSTS"],
        "TF_STATE_ENDPOINT": "",
        **env,
    }
    script = (
        f'export PATH="{fake_bin}:$PATH"\n'
        + (_steps("deploy-staging")["Deploy staging with Terraform"]["run"])
    )
    result = _run(script, run_env, workdir)
    assert result.returncode == 0, result.stdout + result.stderr
    return calls.read_text().splitlines(), workdir


def test_staging_deploys_without_remote_state(tmp_path: Path) -> None:
    result = _validate(REQUIRED, tmp_path)
    assert result.returncode == 0, result.stdout
    assert "::warning title=Staging Terraform state is local::" in result.stdout


def test_staging_bucket_requires_its_region_and_keys(tmp_path: Path) -> None:
    for missing in ("TF_STATE_REGION", "TF_STATE_ACCESS_KEY_ID", "TF_STATE_SECRET_ACCESS_KEY"):
        env = {**REQUIRED, **REMOTE_STATE}
        del env[missing]
        result = _validate(env, tmp_path)
        assert result.returncode == 1
        assert f"TF_STATE_BUCKET is set but {missing} is missing" in result.stdout


def test_staging_with_complete_remote_state_passes_quietly(tmp_path: Path) -> None:
    result = _validate({**REQUIRED, **REMOTE_STATE}, tmp_path)
    assert result.returncode == 0
    assert "warning" not in result.stdout


@pytest.mark.parametrize("missing", sorted(REQUIRED))
def test_other_staging_secrets_stay_required(missing: str, tmp_path: Path) -> None:
    env = {key: value for key, value in REQUIRED.items() if key != missing}
    result = _validate(env, tmp_path)
    assert result.returncode == 1
    assert f"Missing required staging secret: {missing}" in result.stdout


def test_without_a_bucket_terraform_uses_a_local_backend(tmp_path: Path) -> None:
    calls, workdir = _deploy({"TF_STATE_BUCKET": ""}, tmp_path)
    assert calls == ["init -input=false", "apply -auto-approve -input=false"]
    override = (workdir / "local_backend_override.tf").read_text()
    assert override.split() == ["terraform", "{", "backend", '"local"', "{}", "}"]


def test_with_a_bucket_terraform_uses_the_s3_backend(tmp_path: Path) -> None:
    calls, workdir = _deploy(REMOTE_STATE, tmp_path)
    assert calls[0] == (
        "init -input=false -backend-config=bucket=rudix-terraform-state "
        "-backend-config=key=rudix/staging.tfstate -backend-config=region=eu-central-1"
    )
    assert not (workdir / "local_backend_override.tf").exists()


def test_production_still_requires_remote_state() -> None:
    workflow = yaml.safe_load(RELEASE.read_text())
    production = yaml.safe_dump(workflow["jobs"]["deploy-production"])
    for name in ("TF_STATE_BUCKET", "TF_STATE_ACCESS_KEY_ID", "TF_STATE_SECRET_ACCESS_KEY"):
        assert name in production
    assert "local_backend_override" not in production
    assert "Staging Terraform state is local" not in production


def test_deploy_pins_the_parsed_host_key(tmp_path: Path) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    seen = tmp_path / "host_key.txt"
    fake = fake_bin / "terraform"
    fake.write_text(f'#!/bin/sh\nprintf "%s" "$TF_VAR_ssh_host_key" > "{seen}"\n')
    fake.chmod(0o755)
    (tmp_path / "terraform").mkdir()
    (tmp_path / "scripts").mkdir()
    shutil.copy(
        RELEASE.parents[2] / "deploy" / "scripts" / "known_hosts_key.sh", tmp_path / "scripts"
    )
    script = (
        f'export PATH="{fake_bin}:$PATH"\n'
        + (_steps("deploy-staging")["Deploy staging with Terraform"]["run"])
    )
    env = {
        "RUNNER_TEMP": str(tmp_path),
        "TF_STATE_BUCKET": "",
        "TF_STATE_ENDPOINT": "",
        "SSH_KNOWN_HOSTS": "# keyscan\r\n203.0.113.10 ssh-ed25519 AAAAexample\r\n",
    }
    result = _run(script, env, tmp_path / "terraform")
    assert result.returncode == 0, result.stdout + result.stderr
    assert seen.read_text() == "ssh-ed25519 AAAAexample"


def test_deploy_stops_with_a_clear_error_on_an_unusable_known_hosts(tmp_path: Path) -> None:
    (tmp_path / "terraform").mkdir()
    (tmp_path / "scripts").mkdir()
    shutil.copy(
        RELEASE.parents[2] / "deploy" / "scripts" / "known_hosts_key.sh", tmp_path / "scripts"
    )
    env = {"RUNNER_TEMP": str(tmp_path), "TF_STATE_BUCKET": "", "SSH_KNOWN_HOSTS": "staging-host"}
    script = _steps("deploy-staging")["Deploy staging with Terraform"]["run"]
    result = _run(script, env, tmp_path / "terraform")
    assert result.returncode == 1
    assert "::error title=STAGING_SSH_KNOWN_HOSTS has no usable host key::" in result.stdout
    assert "field counts [1]" in result.stderr
