"""deploy/scripts/check_deploy_env.sh: docproc profile settings (R15-02, 1.5.0)."""

from __future__ import annotations

import pytest

from tests.test_deploy_rollout_files import _check_env

_BASE = "\n".join(
    [
        "REDIS_PASSWORD=abc",
        "QDRANT_IMAGE=qdrant/qdrant:v1.12.0",
        "MINIO_IMAGE=minio/minio:RELEASE.2025-01-01T00-00-00Z",
        "RABBITMQ_IMAGE=rabbitmq:3.13-management",
        "CADDY_IMAGE=caddy:2.10.2",
        "AUTH_MFA_ENCRYPTION_KEY=mfa-key",
        "MINIO_ROOT_USER=root-user",
    ]
)
_SECRET = "docproc-shared-secret-value-0123456789"
_COMPLETE = "\n".join(
    [
        _BASE,
        "COMPOSE_PROFILES=mcp,docproc",
        f"DOCPROC_SHARED_SECRET={_SECRET}",
        "DOCPROC_S3_ACCESS_KEY=docproc-user",
        "DOCPROC_S3_SECRET_KEY=docproc-user-secret",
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
_ROOT_MESSAGE = "DOCPROC_S3_ACCESS_KEY must be a bucket-limited MinIO user, not MINIO_ROOT_USER"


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
    assert f"WARNING: {_SECRET_MESSAGE}" in output
    assert f"WARNING: {_CREDENTIALS_MESSAGE}" in output
