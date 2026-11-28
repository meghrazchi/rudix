"""MFA settings, secrets, recovery codes, and the login policy snapshot (0.9.0, R09-02)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pydantic import SecretStr, ValidationError
from test_config import valid_settings_kwargs

from app.core.config import Environment, Settings, settings
from app.core.settings.account_security import validate_account_security
from app.domains.auth.services import mfa_secrets
from app.domains.auth.services.login_policy import LoginPolicySnapshot, MfaEnforcement

_STAGING = {
    "environment": Environment.staging,
    "api_base_url": "https://api-staging.getrudix.com",
    "frontend_base_url": "https://staging.getrudix.com",
    "cors_origins": "https://staging.getrudix.com",
    "malware_scan_clamav_host": "clamav",
}


def test_defaults() -> None:
    loaded = Settings(_env_file=None, **valid_settings_kwargs())  # type: ignore[arg-type]
    assert loaded.auth_mfa_enabled is True
    assert loaded.auth_mfa_issuer == "Rudix"
    assert loaded.auth_mfa_totp_window_steps == 1
    assert loaded.auth_mfa_challenge_ttl_seconds == 300
    assert loaded.auth_mfa_max_attempts == 5
    assert loaded.auth_mfa_encryption_key is None
    assert loaded.auth_mfa_recovery_code_count == 10
    assert loaded.auth_step_up_mode == "mfa_enrolled"
    assert loaded.auth_step_up_ttl_seconds == 300
    section = loaded.sanitized_snapshot()["product_completeness"]
    assert section["auth_mfa_encryption_key_set"] is False
    assert section["auth_step_up_mode"] == "mfa_enrolled"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("auth_mfa_totp_window_steps", 3),
        ("auth_mfa_challenge_ttl_seconds", 30),
        ("auth_mfa_max_attempts", 11),
        ("auth_mfa_recovery_code_count", 4),
        ("auth_step_up_mode", "always"),
        ("auth_step_up_ttl_seconds", 1000),
    ],
)
def test_ranges_are_validated(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **{**valid_settings_kwargs(), field: value})  # type: ignore[arg-type]


def test_staging_needs_a_key_while_mfa_is_enabled() -> None:
    payload = {**valid_settings_kwargs(), **_STAGING}
    payload.pop("connector_credential_encryption_key")
    with pytest.raises(ValidationError, match="AUTH_MFA_ENCRYPTION_KEY"):
        Settings(_env_file=None, **payload)  # type: ignore[arg-type]
    with_mfa_key = Settings(
        _env_file=None,
        **{**payload, "auth_mfa_encryption_key": "mfa-key"},  # type: ignore[arg-type]
    )
    assert with_mfa_key.auth_mfa_encryption_key is not None
    disabled = Settings(_env_file=None, **{**payload, "auth_mfa_enabled": False})  # type: ignore[arg-type]
    validate_account_security(disabled)
    assert disabled.auth_mfa_enabled is False


def test_secret_round_trip_and_key_id_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_mfa_encryption_key", SecretStr("first-key"))
    payload = mfa_secrets.encrypt_secret("JBSWY3DPEHPK3PXP")
    assert payload.key_id == settings.auth_mfa_encryption_key_id
    assert "JBSWY3DPEHPK3PXP" not in payload.ciphertext
    assert mfa_secrets.decrypt_secret(payload.ciphertext, key_id=payload.key_id) == (
        "JBSWY3DPEHPK3PXP"
    )
    with pytest.raises(mfa_secrets.MfaSecretError):
        mfa_secrets.decrypt_secret(payload.ciphertext, key_id="other-key-id")
    monkeypatch.setattr(settings, "auth_mfa_encryption_key", SecretStr("second-key"))
    with pytest.raises(mfa_secrets.MfaSecretError):
        mfa_secrets.decrypt_secret(payload.ciphertext, key_id=payload.key_id)


def test_recovery_codes_format_normalisation_and_hash_key(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    codes, hashes = mfa_secrets.generate_recovery_codes(12)
    assert len(set(codes)) == 12
    assert all(len(code) == 11 and code[5] == "-" for code in codes)
    assert hashes[0] == mfa_secrets.hash_recovery_code(codes[0].upper().replace("-", " "))
    assert mfa_secrets.normalize_recovery_code("ABCDE-FGHIO") == "ABCDEFGH10"
    assert mfa_secrets.normalize_recovery_code("short") is None
    assert mfa_secrets.normalize_recovery_code("ABCDE-FGHU!") is None
    assert mfa_secrets.hash_recovery_code("nope") is None
    monkeypatch.setattr(settings, "auth_mfa_encryption_key", SecretStr("another-key"))
    assert mfa_secrets.hash_recovery_code(codes[0]) != hashes[0]


def test_policy_snapshot_enforcement_states() -> None:
    now = datetime.now(UTC)
    org = uuid4()
    assert LoginPolicySnapshot(organization_id=org).enforcement(now) is MfaEnforcement.none
    grace = LoginPolicySnapshot(
        organization_id=org,
        mfa_required=True,
        mfa_grace_period_days=7,
        mfa_required_since=(now - timedelta(days=1)).replace(tzinfo=None),
    )
    assert grace.enforcement(now) is MfaEnforcement.grace
    assert grace.enrolment_due_at() is not None
    past = grace.model_copy(update={"mfa_required_since": now - timedelta(days=8)})
    assert past.enforcement(now) is MfaEnforcement.enforced
    no_since = LoginPolicySnapshot(organization_id=org, mfa_required=True)
    assert no_since.enrolment_due_at() is None
    assert no_since.enforcement(now) is MfaEnforcement.enforced
