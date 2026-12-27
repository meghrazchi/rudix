"""The connection's settings, read from the credential."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.domains.connectors.providers.hubspot.registration import (
    MAX_HISTORY_MONTHS,
    OBJECT_TYPES,
)
from app.domains.connectors.services.provider_adapter import ConnectorContentError

_EXTRA_KEYS = {
    "companies": "company_properties",
    "deals": "deal_properties",
    "tickets": "ticket_properties",
}


@dataclass(frozen=True)
class SyncConfig:
    objects: tuple[str, ...]
    extras: dict[str, tuple[str, ...]]
    history_months: int
    include_notes: bool
    hub_id: str


def _strings(value: Any) -> list[str]:
    raw = value.split(",") if isinstance(value, str) else value or []
    return list(dict.fromkeys(str(item).strip() for item in raw if str(item).strip()))


def read_config(credential: dict[str, Any]) -> SyncConfig:
    """A setting that is not understood is an error: ignoring it could drop or add records."""
    objects = _strings(credential.get("objects")) or list(OBJECT_TYPES)
    if set(objects) - set(OBJECT_TYPES):
        raise ConnectorContentError("HubSpot setting 'objects' names an unsupported object")
    try:
        months = int(credential.get("history_months") or 0)
    except (TypeError, ValueError) as exc:
        raise ConnectorContentError("HubSpot setting 'history_months' is not a number") from exc
    if not 0 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorContentError("HubSpot setting 'history_months' is out of range")
    include_notes = credential.get("include_notes")
    return SyncConfig(
        objects=tuple(name for name in OBJECT_TYPES if name in objects),
        extras={name: tuple(_strings(credential.get(key))) for name, key in _EXTRA_KEYS.items()},
        history_months=months,
        include_notes=include_notes is None or bool(include_notes),
        hub_id=str(credential.get("hub_id") or ""),
    )
