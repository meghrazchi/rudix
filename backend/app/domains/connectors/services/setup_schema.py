"""Which settings of a connector an admin has to give, and whether given ones are valid.

A connector declares its settings once, as a JSON schema. This module sorts them into three
steps, so setup can ask for as little as possible: ``connect`` (needed to find the customer's
sign-in address), ``choose`` (picked from a list after signing in), and ``advanced`` (has a
default). It checks the parts of JSON schema that connectors use.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal

from app.domains.connectors.schemas.connectors import ProviderRegistration

SetupStep = Literal["connect", "choose", "advanced"]
# In the metadata of a credential: signed in when a choice was needed already (``source_optional``).
MUST_CHOOSE = "must_choose"
_TYPES: dict[str, type] = {"string": str, "integer": int, "boolean": bool, "array": list}


class SettingsError(ValueError):
    """A setting is unknown, not valid, or cannot be changed. The message is safe to show."""


@dataclass(frozen=True)
class SetupField:
    name: str
    step: SetupStep
    required: bool
    definition: dict[str, Any]


def setup_fields(registration: ProviderRegistration) -> list[SetupField]:
    schema = registration.config_schema
    required = schema.get("required", [])
    return [
        SetupField(name, _step(registration, name), name in required, definition)
        for name, definition in schema.get("properties", {}).items()
    ]


def _step(registration: ProviderRegistration, name: str) -> SetupStep:
    if registration.oauth is not None and name in registration.oauth.endpoint_params:
        return "connect"
    return "choose" if name == registration.source_field else "advanced"


def current_settings(
    registration: ProviderRegistration, stored: dict[str, Any] | None
) -> dict[str, Any]:
    """The value of every setting: what was stored, else its default."""
    values = {}
    for field in setup_fields(registration):
        value = (stored or {}).get(field.name, field.definition.get("default"))
        if value is not None:
            values[field.name] = value
    return values


def missing_settings(
    registration: ProviderRegistration, stored: dict[str, Any] | None, *, is_new: bool = False
) -> list[str]:
    """``is_new``: also what only a new connection has to choose (``source_optional``). Without
    it the mark of the first sign-in decides."""
    values = current_settings(registration, stored)
    must_choose = is_new or bool((stored or {}).get(MUST_CHOOSE))
    is_free = registration.source_optional and not must_choose
    needed = None if is_free else registration.source_field
    return [
        field.name
        for field in setup_fields(registration)
        if (field.required or field.name == needed) and values.get(field.name) in (None, "", [])
    ]


def checked_changes(registration: ProviderRegistration, changes: dict[str, Any]) -> dict[str, Any]:
    """``changes`` when all are allowed after sign-in and valid; SettingsError otherwise."""
    fields = {field.name: field for field in setup_fields(registration)}
    for name, value in changes.items():
        field = fields.get(name)
        if field is None:
            raise SettingsError("unknown setting")
        if field.step == "connect":
            # The stored sign-in would be sent to the new address.
            raise SettingsError(f"{name}: connect again to change this")
        _check(name, value, field.definition)
    return changes


def _check(name: str, value: Any, definition: dict[str, Any]) -> None:
    expected = _TYPES.get(definition.get("type", ""))
    if expected is not None and (
        not isinstance(value, expected) or (expected is int and isinstance(value, bool))
    ):
        raise SettingsError(f"{name}: wrong type")
    if "enum" in definition and value not in definition["enum"]:
        raise SettingsError(f"{name}: not one of the choices")
    if isinstance(value, str):
        _check_text(name, value, definition)
    elif isinstance(value, list):
        _check_size(name, len(value), definition.get("minItems", 0), definition.get("maxItems"))
        for entry in value:
            _check(name, entry, definition.get("items", {}))
    elif isinstance(value, int) and not isinstance(value, bool):
        _check_size(name, value, definition.get("minimum"), definition.get("maximum"))


def _check_text(name: str, value: str, definition: dict[str, Any]) -> None:
    _check_size(name, len(value), definition.get("minLength", 0), definition.get("maxLength", 4096))
    pattern = definition.get("pattern")
    if pattern is not None and re.search(pattern, value) is None:
        raise SettingsError(f"{name}: not a valid value")


def _check_size(name: str, size: int, low: int | None, high: int | None) -> None:
    if (low is not None and size < low) or (high is not None and size > high):
        raise SettingsError(f"{name}: too small or too large")
