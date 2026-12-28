"""The words of the account emails in six languages."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

from app.domains.email.safe_text import safe_name

LANGUAGES: tuple[str, ...] = ("en", "de", "es", "fr", "ar", "fa")
DEFAULT_LANGUAGE = "en"
RIGHT_TO_LEFT: frozenset[str] = frozenset({"ar", "fa"})
_LOCALES = Path(__file__).resolve().parent / "locales"
_FILES: dict[str, Path] = {code: _LOCALES / f"{code}.json" for code in LANGUAGES}
_DAY = 24 * 60


def language_of(value: object | None) -> str | None:
    """``de`` for ``de``, ``DE`` or ``de-AT``; None for a language without texts."""
    if not isinstance(value, str):
        return None
    code = value.strip().lower().replace("_", "-").split("-")[0]
    return code if code in LANGUAGES else None


def language_of_preferences(preferences_json: str | None) -> str | None:
    """The language a user chose in the profile (``users.preferences_json``)."""
    try:
        stored = json.loads(preferences_json or "{}")
    except ValueError:
        return None
    return language_of(stored.get("language")) if isinstance(stored, dict) else None


@lru_cache(maxsize=len(LANGUAGES))
def texts(language: str) -> dict[str, Any]:
    loaded: dict[str, Any] = json.loads(_FILES[language].read_text("utf-8"))
    return loaded


def _plural_form(language: str, count: int) -> str:
    if language == "ar":
        if count == 1:
            return "one"
        if count == 2:
            return "two"
        return "few" if 3 <= count <= 10 else "other"
    return "one" if count == 1 else "other"


def duration(language: str, minutes: int) -> str:
    """``30 minutes``, ``24 hours``, ``7 days``: the largest unit that fits evenly."""
    if minutes >= 2 * _DAY and minutes % _DAY == 0:
        unit, count = "days", minutes // _DAY
    elif minutes >= 60 and minutes % 60 == 0:
        unit, count = "hours", minutes // 60
    else:
        unit, count = "minutes", minutes
    forms: dict[str, str] = texts(language)["duration"][unit]
    return forms.get(_plural_form(language, count), forms["other"]).format(n=count)


def role_label(language: str, role: object | None) -> str | None:
    """A built-in role in words; a custom role keeps the name the organization gave it."""
    roles: dict[str, str] = texts(language)["roles"]
    return roles.get(str(role)) or safe_name(role)
