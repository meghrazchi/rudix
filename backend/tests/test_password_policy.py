"""Password policy service (0.9.0, A1, R09-01)."""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.config import settings
from app.domains.auth.services import password_policy
from app.domains.auth.services.password_policy import (
    BUNDLED_LIST_PATH,
    character_class_count,
    load_common_passwords,
    policy_summary,
    validate,
)


@pytest.fixture(autouse=True)
def _defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_password_min_length", 8)
    monkeypatch.setattr(settings, "auth_password_max_length", 128)
    monkeypatch.setattr(settings, "auth_password_required_character_classes", 0)
    monkeypatch.setattr(settings, "auth_password_breach_check", "off")
    monkeypatch.setattr(settings, "auth_password_breach_list_path", None)


def test_default_policy_accepts_a_long_enough_password() -> None:
    assert validate("correct horse battery", email="user@example.com") == []
    # Off by default: a common password still passes, as before 0.9.0.
    assert validate("password", email="user@example.com") == []


def test_length_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    assert validate("short", email=None) == ["too_short"]
    monkeypatch.setattr(settings, "auth_password_max_length", 16)
    assert validate("x" * 17, email=None) == ["too_long"]
    assert validate("x" * 16, email=None) == []


def test_character_classes(monkeypatch: pytest.MonkeyPatch) -> None:
    assert character_class_count("abc") == 1
    assert character_class_count("aB3!") == 4
    monkeypatch.setattr(settings, "auth_password_required_character_classes", 3)
    assert validate("alllowercase", email=None) == ["missing_character_classes"]
    assert validate("Mixed-case1", email=None) == []


def test_password_matching_the_email_is_rejected() -> None:
    assert validate("Someone@Example.com", email="someone@example.com") == ["matches_email"]
    assert validate("someone1", email="someone1@example.com") == ["matches_email"]
    assert validate("someone1", email=None) == []


def test_local_list_rejects_common_passwords_case_insensitively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "auth_password_breach_check", "local_list")
    assert validate("password", email=None) == ["breached"]
    assert validate("PassWord", email=None) == ["breached"]
    assert validate("a-rare passphrase 42", email=None) == []


def test_every_violation_is_reported_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_password_breach_check", "local_list")
    monkeypatch.setattr(settings, "auth_password_required_character_classes", 2)
    assert validate("qwerty", email="qwerty@example.com") == [
        "too_short",
        "missing_character_classes",
        "matches_email",
        "breached",
    ]


def test_bundled_list_has_a_license_header_and_loads_once() -> None:
    first_line = BUNDLED_LIST_PATH.read_text(encoding="utf-8").splitlines()[0]
    assert first_line.startswith("#") and "MIT License" in first_line
    entries = load_common_passwords(str(BUNDLED_LIST_PATH))
    assert len(entries) > 9000
    assert "123456" in entries
    assert not any(entry.startswith("#") for entry in entries)
    assert load_common_passwords(str(BUNDLED_LIST_PATH)) is entries


def test_custom_list_path(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    custom = tmp_path / "list.txt"
    custom.write_text("# comment\n\nHunter2Hunter2\n", encoding="utf-8")
    monkeypatch.setattr(settings, "auth_password_breach_check", "local_list")
    monkeypatch.setattr(settings, "auth_password_breach_list_path", str(custom))
    assert password_policy.is_common_password("hunter2hunter2") is True
    assert validate("password", email=None) == []


def test_policy_summary_reflects_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "auth_password_min_length", 12)
    assert policy_summary() == {
        "min_length": 12,
        "max_length": 128,
        "required_character_classes": 0,
        "breach_check": "off",
    }
