"""0.9.0 settings modules, snapshot section, and shared anchors (S1)."""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from app.core import config as config_module
from app.core.config import Settings
from app.core.settings import account_security, billing
from app.core.settings.account_security import AccountSecuritySettings
from app.core.settings.billing import BillingSettings
from tests.test_settings_split import SNAPSHOT_ENV

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
TASKS = ("A1", "A2", "A3", "B1", "B2", "C1", "C2", "D1")


def _fresh(monkeypatch: pytest.MonkeyPatch, **env: str) -> Settings:
    for name in (
        "BILLING_PROVIDER",
        "AUTH_ONE_TIME_TOKEN_RETENTION_HOURS",
        "STRIPE_SECRET_KEY",
        "STRIPE_WEBHOOK_SECRET",
        "AUTH_EMAIL_VERIFICATION_REQUIRED",
        "AUTH_EMAIL_VERIFICATION_ENFORCED_FROM",
        "EMAIL_PROVIDER",
        "EMAIL_CAPTURE_DIR",
    ):
        monkeypatch.delenv(name, raising=False)
    for key, value in {**SNAPSHOT_ENV, **env}.items():
        monkeypatch.setenv(key, value)
    return Settings(_env_file=None)  # type: ignore[call-arg]


def test_defaults_keep_todays_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = _fresh(monkeypatch)
    assert loaded.billing_provider == "none"
    assert loaded.auth_one_time_token_retention_hours == 24
    assert issubclass(Settings, AccountSecuritySettings)
    assert issubclass(Settings, BillingSettings)


def test_values_are_validated(monkeypatch: pytest.MonkeyPatch) -> None:
    # B1: stripe needs its secret key and webhook secret (placeholders here).
    stripe = _fresh(
        monkeypatch,
        BILLING_PROVIDER="stripe",
        STRIPE_SECRET_KEY="sk_test_placeholder",
        STRIPE_WEBHOOK_SECRET="whsec_placeholder",
    )
    assert stripe.billing_provider == "stripe"
    monkeypatch.delenv("STRIPE_SECRET_KEY")
    with pytest.raises(ValidationError, match="STRIPE_SECRET_KEY"):
        _fresh(monkeypatch, BILLING_PROVIDER="stripe")
    with pytest.raises(ValidationError):
        _fresh(monkeypatch, BILLING_PROVIDER="paypal")
    with pytest.raises(ValidationError):
        _fresh(monkeypatch, AUTH_ONE_TIME_TOKEN_RETENTION_HOURS="0")


def test_snapshot_has_the_product_completeness_section(monkeypatch: pytest.MonkeyPatch) -> None:
    section = _fresh(monkeypatch).sanitized_snapshot()["product_completeness"]
    assert section["billing_provider"] == "none"
    assert section["auth_one_time_token_retention_hours"] == 24
    # Later tasks add keys after their anchors: booleans and sanitized values only.
    assert section["stripe_secret_key_set"] is False
    assert "stripe_secret_key" not in section
    # A1 (R09-01): values and booleans only.
    assert section["auth_email_verification_required"] is False
    assert section["auth_email_verification_enforced_from_set"] is False
    assert section["auth_password_breach_check"] == "off"
    assert section["auth_password_breach_list_path_set"] is False
    assert section["email_capture_dir_set"] is False
    assert section["tracing_propagate_to_hosts_set"] is False
    assert section["worker_metrics_compact_dead_files"] is True
    source = (BACKEND_DIR / "app/core/settings/snapshot.py").read_text()
    for task in TASKS:
        assert f"# anchor: v090-{task}" in source


def test_validators_run_from_the_settings_model_validator(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []
    monkeypatch.setattr(
        config_module, "validate_account_security", lambda s: calls.append("account")
    )
    monkeypatch.setattr(config_module, "validate_billing", lambda s: calls.append("billing"))
    _fresh(monkeypatch)
    assert calls == ["account", "billing"]
    # The stubs accept a settings object and change nothing.
    loaded = _fresh(monkeypatch)
    account_security.validate_account_security(loaded)
    billing.validate_billing(loaded)
    assert loaded.billing_provider == "none"


def test_no_setting_is_defined_by_two_bases() -> None:
    owners: dict[str, str] = {}
    duplicates: list[str] = []
    for base in Settings.__mro__:
        if not (isinstance(base, type) and issubclass(base, BaseModel)) or base is Settings:
            continue
        for name in inspect.get_annotations(base):
            if name.startswith("_") or name == "model_config":
                continue
            if name in owners and owners[name] != base.__name__:
                duplicates.append(f"{name}: {owners[name]} and {base.__name__}")
            owners.setdefault(name, base.__name__)
    assert duplicates == []


def test_module_anchors_exist() -> None:
    account = inspect.getsource(account_security)
    for task in ("A1", "A2", "A3"):
        assert account.count(f"# v090-{task}") == 2
    billing_source = inspect.getsource(billing)
    for task in ("B1", "B2"):
        assert billing_source.count(f"# v090-{task}") == 2
    router = (BACKEND_DIR / "app/api/router.py").read_text()
    celery = (BACKEND_DIR / "app/workers/celery_app.py").read_text()
    env_example = (REPO_DIR / ".env.example").read_text()
    assert "# --- Product completeness (0.9.0) ---" in env_example
    assert "\nBILLING_PROVIDER=none\n" in env_example
    for task in TASKS:
        assert router.count(f"# anchor: v090-{task}\n") == 2
        assert env_example.count(f"# anchor: v090-{task}\n") == 1
    for task in ("S1", "A1", "B1", "D1"):
        assert celery.count(f"# anchor: v090-{task}\n") == 3
    assert "# v090-A1" in (BACKEND_DIR / "app/workers/account_tasks.py").read_text()


# ── A1 (R09-01) ─────────────────────────────────────────────────────────────────


def test_a1_defaults_keep_todays_behaviour(monkeypatch: pytest.MonkeyPatch) -> None:
    loaded = _fresh(monkeypatch)
    assert loaded.auth_email_verification_required is False
    assert loaded.auth_email_verification_enforced_from is None
    assert loaded.auth_email_verification_token_ttl_seconds == 86400
    assert loaded.auth_password_reset_token_ttl_seconds == 1800
    assert loaded.auth_password_min_length == 8
    assert loaded.auth_password_max_length == 128
    assert loaded.auth_password_required_character_classes == 0
    assert loaded.auth_password_breach_check == "off"
    assert loaded.auth_password_breach_list_path is None
    assert loaded.rate_limit_auth_recovery_ip_requests == 10
    assert loaded.rate_limit_auth_recovery_email_requests == 3
    assert loaded.rate_limit_auth_recovery_window_seconds == 3600
    assert loaded.rate_limit_auth_invitation_accept_ip_requests == 20


def test_a1_verification_requires_an_enforcement_date(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="AUTH_EMAIL_VERIFICATION_ENFORCED_FROM"):
        _fresh(monkeypatch, AUTH_EMAIL_VERIFICATION_REQUIRED="true")
    loaded = _fresh(
        monkeypatch,
        AUTH_EMAIL_VERIFICATION_REQUIRED="true",
        AUTH_EMAIL_VERIFICATION_ENFORCED_FROM="2026-12-01T00:00:00Z",
    )
    assert loaded.auth_email_verification_enforced_from is not None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("AUTH_EMAIL_VERIFICATION_TOKEN_TTL_SECONDS", "299"),
        ("AUTH_EMAIL_VERIFICATION_TOKEN_TTL_SECONDS", "604801"),
        ("AUTH_PASSWORD_RESET_TOKEN_TTL_SECONDS", "86401"),
        ("AUTH_PASSWORD_MIN_LENGTH", "7"),
        ("AUTH_PASSWORD_MAX_LENGTH", "15"),
        ("AUTH_PASSWORD_REQUIRED_CHARACTER_CLASSES", "5"),
        ("AUTH_PASSWORD_BREACH_CHECK", "online"),
    ],
)
def test_a1_bounds(monkeypatch: pytest.MonkeyPatch, name: str, value: str) -> None:
    with pytest.raises(ValidationError):
        _fresh(monkeypatch, **{name: value})


def test_a1_min_length_must_not_exceed_max(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValidationError, match="AUTH_PASSWORD_MIN_LENGTH"):
        _fresh(monkeypatch, AUTH_PASSWORD_MIN_LENGTH="64", AUTH_PASSWORD_MAX_LENGTH="32")


def test_a1_capture_provider_only_in_development_and_test(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    loaded = _fresh(
        monkeypatch, ENVIRONMENT="test", EMAIL_PROVIDER="capture", EMAIL_CAPTURE_DIR=str(tmp_path)
    )
    assert loaded.email_provider == "capture"
    with pytest.raises(ValidationError, match="EMAIL_CAPTURE_DIR"):
        _fresh(monkeypatch, ENVIRONMENT="test", EMAIL_PROVIDER="capture")
    # Staging and production need https URLs first; check the A1 rule on its own.
    for environment in ("staging", "production"):
        loaded.environment = config_module.Environment(environment)
        with pytest.raises(ValueError, match="EMAIL_PROVIDER=capture"):
            account_security.validate_account_security(loaded)
