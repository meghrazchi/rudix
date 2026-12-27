"""The connection's settings, checked before anything is sent."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from app.domains.connectors.providers.salesforce.registration import MY_DOMAIN_PATTERN
from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorContentError,
)

# Sync order: articles first.
OBJECT_CHOICES: dict[str, str] = {
    "knowledge": "Knowledge",
    "case": "Case",
    "account": "Account",
    "opportunity": "Opportunity",
}
_HOST = re.compile(rf"{MY_DOMAIN_PATTERN}\.my\.salesforce\.com")
_EXTRA_FIELD = re.compile(r"(Knowledge|Case|Account|Opportunity)\.([A-Za-z][A-Za-z0-9_]{0,79})")


def instance_origin(value: Any) -> str:
    """``https://<host>`` of the org, or ConnectorAuthError when it is not a Salesforce host."""
    try:
        parts = urlsplit(str(value or ""))
        port = parts.port
    except ValueError:
        raise ConnectorAuthError("Salesforce instance address is not valid") from None
    valid = (
        parts.scheme == "https"
        and port is None
        and "@" not in parts.netloc
        and parts.path in ("", "/")
        and not parts.query
        and not parts.fragment
        and _HOST.fullmatch(parts.hostname or "") is not None
    )
    if not valid:
        raise ConnectorAuthError("Salesforce instance address is missing or not valid")
    return f"https://{parts.hostname}"


@dataclass(frozen=True)
class SalesforceConfig:
    access_token: str = field(repr=False)
    origin: str
    objects: tuple[str, ...]
    extra_fields: dict[str, tuple[str, ...]]
    history_months: int
    stop_percent: int

    @classmethod
    def parse(cls, credential: dict[str, Any], source: str | None = None) -> SalesforceConfig:
        """``source``: one object chosen as the external source, instead of the setting."""
        token = credential.get("access_token")
        if not isinstance(token, str) or not token:
            raise ConnectorAuthError("Salesforce access token is missing")
        chosen = [source] if source else (_strings(credential, "objects") or ["knowledge"])
        if any(name not in OBJECT_CHOICES for name in chosen):
            raise ConnectorContentError("Salesforce setting 'objects' is not valid")
        extra: dict[str, list[str]] = {}
        for name in _strings(credential, "extra_fields"):
            match = _EXTRA_FIELD.fullmatch(name)
            if match is None:
                raise ConnectorContentError("Salesforce setting 'extra_fields' is not valid")
            extra.setdefault(match[1], []).append(match[2])
        return cls(
            access_token=token,
            origin=instance_origin(credential.get("instance_url")),
            objects=tuple(name for name in OBJECT_CHOICES if name in chosen),
            extra_fields={name: tuple(fields) for name, fields in extra.items()},
            history_months=_integer(credential, "history_months", 12, 0, 120),
            stop_percent=_integer(credential, "api_usage_stop_percent", 60, 5, 90),
        )


def _strings(credential: dict[str, Any], key: str) -> list[str]:
    value = credential.get(key)
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
        raise ConnectorContentError(f"Salesforce setting {key!r} is not valid")
    return [entry.strip() for entry in value if entry.strip()]


def _integer(credential: dict[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = credential.get(key)
    if value is None:
        return default
    if type(value) is not int or not low <= value <= high:
        raise ConnectorContentError(f"Salesforce setting {key!r} is not valid")
    return value
