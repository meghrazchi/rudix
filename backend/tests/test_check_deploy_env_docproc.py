"""deploy/scripts/check_deploy_env.sh: docproc profile settings (R15-02, 1.5.0)."""

from __future__ import annotations

import pytest

from tests.test_deploy_rollout_files import _check_env

_BASE = "\n".join(
    [
        "REDIS_PASSWORD=abc",
        "QDRANT_IMAGE=qdrant/qdrant:v1.12.0",
        "RABBITMQ_IMAGE=rabbitmq:3.13-management",
        "CADDY_IMAGE=caddy:2.10.2",
        "AUTH_MFA_ENCRYPTION_KEY=mfa-key",
        "OBJECT_STORAGE_ROOT_USER=root-user",
    ]
)
_SECRET = "docproc-shared-secret-value-0123456789"
_DIGEST = "ghcr.io/example/rudix/docproc@sha256:" + "b" * 64
_COMPLETE = "\n".join(
    [
        _BASE,
        "COMPOSE_PROFILES=mcp,docproc",
        f"DOCPROC_SHARED_SECRET={_SECRET}",
        "DOCPROC_S3_ACCESS_KEY=docproc-user",
        "DOCPROC_S3_SECRET_KEY=docproc-user-secret",
        f"RUDIX_DOCPROC_IMAGE={_DIGEST}",
    ]
)
_SECRET_MESSAGE = (
    "DOCPROC_SHARED_SECRET must be set to at least 32 characters when the docproc profile "
    "is enabled"
)
_CREDENTIALS_MESSAGE = (
    "DOCPROC_S3_ACCESS_KEY and DOCPROC_S3_SECRET_KEY must be set when the docproc profile "
    "is enabled"
)
_IMAGE_KEY = "RUDIX_DOCPROC_IMAGE"
_ROOT_MESSAGE = "DOCPROC_S3_ACCESS_KEY must be a bucket-limited key, not OBJECT_STORAGE_ROOT_USER"


def test_profile_off_needs_no_docproc_settings() -> None:
    code, output = _check_env(_BASE)
    assert code == 0, output
    assert "DOCPROC" not in output


def test_complete_settings_pass_and_values_are_never_printed() -> None:
    code, output = _check_env(_COMPLETE)
    assert code == 0, output
    assert "0 error(s), 0 warning(s)" in output
    for value in (_SECRET, "docproc-user-secret", "docproc-user"):
        assert value not in output


def test_profile_from_the_environment_counts() -> None:
    code, output = _check_env(_BASE, COMPOSE_PROFILES="docproc")
    assert code == 1
    assert _SECRET_MESSAGE in output
    assert f"{_IMAGE_KEY} is not set" in output
    assert _CREDENTIALS_MESSAGE in output


@pytest.mark.parametrize("secret", ["", "too-short-secret"])
def test_missing_or_short_secret_is_an_error(secret: str) -> None:
    content = _COMPLETE.replace(
        f"DOCPROC_SHARED_SECRET={_SECRET}", f"DOCPROC_SHARED_SECRET={secret}"
    )
    code, output = _check_env(content)
    assert code == 1
    assert f"ERROR: {_SECRET_MESSAGE}" in output
    assert "too-short-secret" not in output


@pytest.mark.parametrize("key", ["DOCPROC_S3_ACCESS_KEY", "DOCPROC_S3_SECRET_KEY"])
def test_missing_credentials_are_an_error(key: str) -> None:
    content = "\n".join(line for line in _COMPLETE.splitlines() if not line.startswith(key))
    code, output = _check_env(content)
    assert code == 1
    assert f"ERROR: {_CREDENTIALS_MESSAGE}" in output


def test_root_user_credentials_are_refused() -> None:
    content = _COMPLETE.replace(
        "DOCPROC_S3_ACCESS_KEY=docproc-user", "DOCPROC_S3_ACCESS_KEY=root-user"
    )
    code, output = _check_env(content)
    assert code == 1
    assert f"ERROR: {_ROOT_MESSAGE}" in output
    assert "root-user" not in output


def test_staging_findings_are_warnings() -> None:
    code, output = _check_env(f"{_BASE}\nCOMPOSE_PROFILES=docproc", target="staging")
    assert code == 0
    assert f"WARNING: {_IMAGE_KEY} is not set" in output
    assert f"WARNING: {_SECRET_MESSAGE}" in output
    assert f"WARNING: {_CREDENTIALS_MESSAGE}" in output


def _without_image(content: str) -> str:
    return "\n".join(line for line in content.splitlines() if not line.startswith(_IMAGE_KEY))


def test_missing_image_is_an_error_naming_only_the_key() -> None:
    code, output = _check_env(_without_image(_COMPLETE))
    assert code == 1
    assert f"ERROR: {_IMAGE_KEY} is not set; pin the running version" in output


@pytest.mark.parametrize(
    ("image", "message"),
    [
        ("registry.invalid/rudix/docproc", "has no tag or digest"),
        ("registry.invalid/rudix/docproc:latest", "uses :latest"),
    ],
)
def test_unpinned_image_is_an_error(image: str, message: str) -> None:
    content = f"{_without_image(_COMPLETE)}\n{_IMAGE_KEY}={image}"
    code, output = _check_env(content)
    assert code == 1
    assert f"{_IMAGE_KEY} {message}" in output


def test_tagged_image_passes() -> None:
    content = f"{_without_image(_COMPLETE)}\n{_IMAGE_KEY}=registry.invalid/rudix/docproc:1.5.0"
    code, output = _check_env(content)
    assert code == 0, output


def test_release_digest_in_the_process_environment_counts() -> None:
    code, output = _check_env(_without_image(_COMPLETE), **{_IMAGE_KEY: _DIGEST})
    assert code == 0, output
    assert "0 error(s), 0 warning(s)" in output
    assert _DIGEST not in output


def test_unpinned_process_environment_image_is_refused() -> None:
    code, output = _check_env(
        _without_image(_COMPLETE), **{_IMAGE_KEY: "registry.invalid/rudix/docproc:latest"}
    )
    assert code == 1
    assert f"{_IMAGE_KEY} uses :latest" in output


def test_unpinned_image_can_be_downgraded_like_the_others() -> None:
    content = f"{_without_image(_COMPLETE)}\n{_IMAGE_KEY}=registry.invalid/rudix/docproc:latest"
    code, output = _check_env(content, DEPLOY_ALLOW_UNPINNED_IMAGES="true")
    assert code == 0
    assert f"WARNING: {_IMAGE_KEY} uses :latest" in output


def test_image_is_not_required_when_the_profile_is_off() -> None:
    code, output = _check_env(_BASE)
    assert code == 0, output
    assert _IMAGE_KEY not in output


def test_process_environment_image_wins_over_the_env_file() -> None:
    stale = f"{_without_image(_COMPLETE)}\n{_IMAGE_KEY}=registry.invalid/rudix/docproc:latest"
    code, output = _check_env(stale, **{_IMAGE_KEY: _DIGEST})
    assert code == 0, output
    assert f"{_IMAGE_KEY} uses :latest" not in output
    code, output = _check_env(_COMPLETE, **{_IMAGE_KEY: "registry.invalid/rudix/docproc:latest"})
    assert code == 1
    assert f"{_IMAGE_KEY} uses :latest" in output


def test_root_user_with_its_old_name_is_refused() -> None:
    content = _COMPLETE.replace("OBJECT_STORAGE_ROOT_USER", "MINIO_ROOT_USER").replace(
        "DOCPROC_S3_ACCESS_KEY=docproc-user", "DOCPROC_S3_ACCESS_KEY=root-user"
    )
    code, output = _check_env(content)
    assert code == 1 and f"ERROR: {_ROOT_MESSAGE}" in output
