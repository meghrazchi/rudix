"""Password policy for reset, invitation accept, and change-password (0.9.0, A1, R09-01).

:func:`validate` returns violation codes, never the password: ``too_short``, ``too_long``,
``missing_character_classes``, ``matches_email``, ``breached``. An empty list means the
password is acceptable. Limits come from ``AUTH_PASSWORD_*`` settings.

``AUTH_PASSWORD_BREACH_CHECK=local_list`` compares the password case-insensitively with a
common-password list (the bundled SecLists 10k list, MIT, unless
``AUTH_PASSWORD_BREACH_LIST_PATH`` names another file). The list is read once per path and
kept as a ``frozenset``; nothing goes over the network.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from app.core.config import settings
from app.core.logging import get_logger

PasswordViolation = Literal[
    "too_short",
    "too_long",
    "missing_character_classes",
    "matches_email",
    "breached",
]

BUNDLED_LIST_PATH = Path(__file__).resolve().parent.parent / "data" / "common_passwords.txt"

_logger = get_logger("events.auth.password_policy")


@lru_cache(maxsize=4)
def load_common_passwords(path: str) -> frozenset[str]:
    """Read a newline-separated list once; ``#`` lines are comments. Lower-cased entries."""
    entries: set[str] = set()
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            value = line.strip()
            if value and not value.startswith("#"):
                entries.add(value.casefold())
    _logger.info("auth.password_policy.list_loaded", entries=len(entries))
    return frozenset(entries)


def _breach_list_path() -> str:
    return settings.auth_password_breach_list_path or str(BUNDLED_LIST_PATH)


def character_class_count(password: str) -> int:
    """Lower case, upper case, digit, and other characters present (0..4)."""
    classes = (
        any(ch.islower() for ch in password),
        any(ch.isupper() for ch in password),
        any(ch.isdigit() for ch in password),
        any(not ch.isalnum() for ch in password),
    )
    return sum(classes)


def _matches_email(password: str, email: str | None) -> bool:
    if not email:
        return False
    folded = password.casefold()
    normalized = email.strip().casefold()
    local_part = normalized.split("@", maxsplit=1)[0]
    return folded == normalized or (len(local_part) >= 3 and folded == local_part)


def is_common_password(password: str) -> bool:
    return password.casefold() in load_common_passwords(_breach_list_path())


def validate(password: str, *, email: str | None) -> list[PasswordViolation]:
    """Return every violation code for ``password`` in a fixed order (empty when valid)."""
    violations: list[PasswordViolation] = []
    if len(password) < settings.auth_password_min_length:
        violations.append("too_short")
    if len(password) > settings.auth_password_max_length:
        violations.append("too_long")
    required_classes = settings.auth_password_required_character_classes
    if required_classes and character_class_count(password) < required_classes:
        violations.append("missing_character_classes")
    if _matches_email(password, email):
        violations.append("matches_email")
    if settings.auth_password_breach_check == "local_list" and is_common_password(password):
        violations.append("breached")
    return violations


def policy_summary() -> dict[str, object]:
    """The active rules, safe to return to clients next to a violation list."""
    return {
        "min_length": settings.auth_password_min_length,
        "max_length": settings.auth_password_max_length,
        "required_character_classes": settings.auth_password_required_character_classes,
        "breach_check": settings.auth_password_breach_check,
    }
