"""Deploy wiring of the docproc image (1.5.0, R15-08).

The release deploys the signed docproc digest next to the api and worker images, promotes it
only when staging passed it, and rollback restores the tag's docproc image when it exists.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_RELEASE = _REPO / ".github" / "workflows" / "release.yml"
_SCRIPTS = _REPO / "deploy" / "scripts"
_TERRAFORM = _REPO / "deploy" / "terraform"
_DIGEST = "sha256:" + "c" * 64


def _jobs() -> dict[str, Any]:
    document = yaml.safe_load(_RELEASE.read_text())
    assert isinstance(document, dict)
    return document["jobs"]


def _step(job: dict[str, Any], name: str) -> dict[str, Any]:
    (step,) = [s for s in job["steps"] if s.get("name") == name]
    return step


def test_terraform_writes_the_docproc_image_only_when_set() -> None:
    main = (_TERRAFORM / "main.tf").read_text()
    assert '%{if var.docproc_image != ""~}\nRUDIX_DOCPROC_IMAGE=${var.docproc_image}' in main
    assert "docproc_image    = var.docproc_image" in main
    block = (_TERRAFORM / "variables.tf").read_text().split('variable "docproc_image"')[1]
    block = block.split("\n}")[0]
    assert 'default     = ""' in block


@pytest.mark.parametrize(
    ("job", "step", "source"),
    [
        ("deploy-staging", "Deploy staging with Terraform", "build-images"),
        ("deploy-production", "Deploy production with Terraform", "verify-staged"),
    ],
)
def test_release_passes_the_docproc_digest_to_terraform(job: str, step: str, source: str) -> None:
    env = _step(_jobs()[job], step)["env"]
    assert env["TF_VAR_docproc_image"] == (f"${{{{ needs.{source}.outputs.docproc_image }}}}")


@pytest.mark.parametrize(
    ("job", "step", "source"),
    [
        ("deploy-staging", "Check staging env file", "build-images"),
        ("deploy-production", "Check production env file", "verify-staged"),
    ],
)
def test_env_check_sees_the_release_digest(job: str, step: str, source: str) -> None:
    env = _step(_jobs()[job], step)["env"]
    assert env["RUDIX_DOCPROC_IMAGE"] == f"${{{{ needs.{source}.outputs.docproc_image }}}}"


def test_staging_passes_the_docproc_image_and_production_resolves_it() -> None:
    jobs = _jobs()
    tag = _step(jobs["deploy-staging"], "Promote staged digests (staging-passed-<sha>)")
    assert tag["env"]["DOCPROC_IMAGE"] == "${{ needs.build-images.outputs.docproc_image }}"
    assert '"docproc=${DOCPROC_IMAGE}"' in tag["run"]
    verify = jobs["verify-staged"]
    assert verify["outputs"]["docproc_image"] == "${{ steps.digests.outputs.docproc_image }}"
    resolve = _step(verify, "Resolve staging-passed digests")["run"]
    assert 'resolve "${IMAGE_BASE}/docproc:staging-passed-${COMMIT_SHA}"' in resolve
    assert 'echo "docproc_image=${docproc_image}"' in resolve


def test_production_verifies_signature_and_promotes_docproc_unchanged() -> None:
    job = _jobs()["deploy-production"]
    assert job["env"]["DEPLOY_DOCPROC_IMAGE"] == (
        "${{ needs.verify-staged.outputs.docproc_image }}"
    )
    verify = _step(job, "Verify image signatures")["run"]
    assert '"${DEPLOY_DOCPROC_IMAGE}"; do' in verify
    promote = _step(job, "Tag released digests and assert promotion")["run"]
    assert '"docproc=${DEPLOY_DOCPROC_IMAGE}"' in promote
    # Byte-identical to what staging passed, like api and worker.
    assert "for name in api worker docproc; do" in promote
    metadata = _step(job, "Write production deployment metadata")["run"]
    assert '"docproc": os.environ["DEPLOY_DOCPROC_IMAGE"]' in metadata


def test_staging_metadata_lists_the_docproc_image() -> None:
    step = _step(_jobs()["deploy-staging"], "Write staging deployment metadata")
    assert step["env"]["DEPLOY_DOCPROC_IMAGE"] == (
        "${{ needs.build-images.outputs.docproc_image }}"
    )
    assert '"docproc": os.environ["DEPLOY_DOCPROC_IMAGE"]' in step["run"]


def _run(script: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    if shutil.which("bash") is None:
        pytest.skip("bash is required")
    return subprocess.run(
        ["bash", str(script), *args],
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), **env},
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )


def _fake_docker(directory: Path, missing: str = "", broken: str = "") -> Path:
    """A `docker` that resolves every image to one digest.

    Refs containing `missing` fail with a registry "not found"; refs containing `broken` fail
    with an unrelated registry error.
    """
    binary = directory / "docker"
    binary.write_text(
        "#!/bin/sh\n"
        'ref="$(eval echo \\"\\${$#}\\")"\n'
        f'if [ -n "{missing}" ] && printf %s "$ref" | grep -q "{missing}"; then\n'
        '  echo "ERROR: $ref: not found" >&2; exit 1; fi\n'
        f'if [ -n "{broken}" ] && printf %s "$ref" | grep -q "{broken}"; then\n'
        '  echo "ERROR: toomanyrequests: rate limited" >&2; exit 1; fi\n'
        f"echo {_DIGEST}\n"
    )
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    return directory


def _rollback(
    tmp_path: Path, missing: str = "", broken: str = ""
) -> subprocess.CompletedProcess[str]:
    return _run(
        _SCRIPTS / "rollback.sh",
        {
            "PATH": f"{_fake_docker(tmp_path, missing, broken)}:{os.environ.get('PATH', '')}",
            "DEPLOY_REGISTRY": "ghcr.io",
            "DEPLOY_IMAGE_NAMESPACE": "example/rudix",
            "ROLLBACK_COMMIT_SHA": "a" * 40,
            "ROLLBACK_RESOLVE_ONLY": "true",
        },
        "production",
        "v1.5.0",
    )


def test_rollback_resolves_the_docproc_image_of_the_tag(tmp_path: Path) -> None:
    result = _rollback(tmp_path)
    assert result.returncode == 0, result.stderr
    assert f"docproc:  ghcr.io/example/rudix/docproc@{_DIGEST}" in result.stdout


def test_rollback_to_a_release_without_docproc_leaves_it_unset(tmp_path: Path) -> None:
    result = _rollback(tmp_path, missing="docproc")
    assert result.returncode == 0, result.stderr
    assert "no docproc image; engines must be python" in result.stdout
    assert f"api:      ghcr.io/example/rudix/api@{_DIGEST}" in result.stdout


def test_rollback_still_fails_when_the_api_image_is_missing(tmp_path: Path) -> None:
    result = _rollback(tmp_path, missing="/api:")
    assert result.returncode != 0


def test_rollback_hands_the_docproc_image_to_the_remote_script() -> None:
    text = (_SCRIPTS / "rollback.sh").read_text()
    assert 'ROLLBACK_DOCPROC_IMAGE="$docproc_image"' in text
    remote = (_SCRIPTS / "rollback_compose_remote.sh").read_text()
    assert 'if [ -n "${ROLLBACK_DOCPROC_IMAGE:-}" ]; then' in remote
    assert "RUDIX_DOCPROC_IMAGE=%s" in remote
    deploy = (_SCRIPTS / "deploy_compose_remote.sh").read_text()
    assert 'if [ -n "${DEPLOY_DOCPROC_IMAGE:-}" ]; then' in deploy


def test_rollback_fails_loudly_when_the_docproc_lookup_errors(tmp_path: Path) -> None:
    result = _rollback(tmp_path, broken="docproc")
    assert result.returncode != 0
    assert "Could not look up" in result.stderr
    assert "rate limited" in result.stderr


def _rewrite(tmp_path: Path, env: str, images: str) -> str:
    if shutil.which("sh") is None or shutil.which("awk") is None:
        pytest.skip("sh and awk are required")
    env_file = tmp_path / ".env"
    images_file = tmp_path / ".rollback-images.env"
    env_file.write_text(env)
    images_file.write_text(images)
    subprocess.run(
        ["sh", str(_SCRIPTS / "rollback_env_rewrite.sh"), str(env_file), str(images_file)],
        check=True,
        timeout=30,
    )
    return env_file.read_text()


_IMAGES = "RUDIX_API_IMAGE=api@sha256:1\nRUDIX_WORKER_IMAGE=worker@sha256:2\n"


def test_rewrite_drops_the_docproc_profile_without_a_docproc_image(tmp_path: Path) -> None:
    env = "A=1\nRUDIX_DOCPROC_IMAGE=old\nRUDIX_API_IMAGE=old\nCOMPOSE_PROFILES=mcp,docproc\n"
    out = _rewrite(tmp_path, env, _IMAGES)
    assert "COMPOSE_PROFILES=mcp\n" in out
    assert "RUDIX_DOCPROC_IMAGE" not in out
    assert "RUDIX_API_IMAGE=api@sha256:1" in out
    assert "A=1" in out


def test_rewrite_handles_quotes_spaces_and_only_docproc(tmp_path: Path) -> None:
    out = _rewrite(tmp_path, 'COMPOSE_PROFILES="docproc, pooler"\n', _IMAGES)
    assert "COMPOSE_PROFILES=pooler\n" in out
    out = _rewrite(tmp_path, "COMPOSE_PROFILES=docproc\n", _IMAGES)
    assert "COMPOSE_PROFILES=\n" in out


def test_rewrite_handles_an_exported_profile_line(tmp_path: Path) -> None:
    out = _rewrite(tmp_path, "  export COMPOSE_PROFILES=mcp,docproc\n", _IMAGES)
    assert "  export COMPOSE_PROFILES=mcp\n" in out


def test_rewrite_keeps_the_docproc_profile_with_a_docproc_image(tmp_path: Path) -> None:
    images = _IMAGES + "RUDIX_DOCPROC_IMAGE=docproc@sha256:3\n"
    out = _rewrite(tmp_path, "COMPOSE_PROFILES=mcp,docproc\n", images)
    assert "COMPOSE_PROFILES=mcp,docproc\n" in out
    assert "RUDIX_DOCPROC_IMAGE=docproc@sha256:3" in out


def test_remote_script_uses_the_env_rewrite_helper() -> None:
    remote = (_SCRIPTS / "rollback_compose_remote.sh").read_text()
    assert "rollback_env_rewrite.sh" in remote
    assert "sh ./.rollback-env-rewrite.sh .env .rollback-images.env" in remote
