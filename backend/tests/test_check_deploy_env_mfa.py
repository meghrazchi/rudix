"""deploy/scripts/check_deploy_env.sh: MFA encryption key check (R10-05, 1.0.0)."""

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
    ]
)
_MESSAGE = (
    "AUTH_MFA_ENABLED is true but neither AUTH_MFA_ENCRYPTION_KEY nor "
    "CONNECTOR_CREDENTIAL_ENCRYPTION_KEY is set; the API refuses to start in staging "
    "and production"
)
_SECRET = "s3cr3t-value-never-printed"


def test_production_without_any_key_is_an_error() -> None:
    code, output = _check_env(_BASE)
    assert code == 1
    assert f"ERROR: {_MESSAGE}" in output
    assert "1 error(s)" in output


def test_production_error_is_not_downgraded_by_allow_unpinned_images() -> None:
    code, output = _check_env(_BASE, DEPLOY_ALLOW_UNPINNED_IMAGES="true")
    assert code == 1
    assert f"ERROR: {_MESSAGE}" in output


@pytest.mark.parametrize("key", ["AUTH_MFA_ENCRYPTION_KEY", "CONNECTOR_CREDENTIAL_ENCRYPTION_KEY"])
def test_either_key_satisfies_the_check_and_values_are_never_printed(key: str) -> None:
    code, output = _check_env(f"{_BASE}\n{key}={_SECRET}")
    assert code == 0, output
    assert "0 error(s), 0 warning(s)" in output
    assert _SECRET not in output


def test_an_empty_key_counts_as_missing() -> None:
    code, output = _check_env(
        f"{_BASE}\nAUTH_MFA_ENCRYPTION_KEY=\nCONNECTOR_CREDENTIAL_ENCRYPTION_KEY="
    )
    assert code == 1
    assert _MESSAGE in output


@pytest.mark.parametrize("value", ["false", "FALSE", "0", "off", "no"])
def test_mfa_disabled_needs_no_key(value: str) -> None:
    code, output = _check_env(f"{_BASE}\nAUTH_MFA_ENABLED={value}")
    assert code == 0, output
    assert _MESSAGE not in output


def test_explicit_true_still_needs_a_key() -> None:
    code, output = _check_env(f"{_BASE}\nAUTH_MFA_ENABLED=true")
    assert code == 1
    assert _MESSAGE in output


def test_staging_without_any_key_is_a_warning() -> None:
    code, output = _check_env(_BASE, target="staging")
    assert code == 0
    assert f"WARNING: {_MESSAGE}" in output
    assert "0 error(s), 1 warning(s)" in output
