"""The connection's Zoom settings, checked."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from app.domains.connectors.services.provider_adapter import (
    ConnectorAuthError,
    ConnectorPermissionError,
)

DEFAULT_HISTORY_MONTHS = 12
MAX_HISTORY_MONTHS = 60


@dataclass(frozen=True)
class ZoomConfig:
    history_months: int


def read_token(credential: Mapping[str, Any]) -> str:
    token = str(credential.get("access_token") or "").strip()
    if not token:
        raise ConnectorAuthError("Zoom is not connected. Connect again.")
    return token


def parse_config(credential: Mapping[str, Any]) -> ZoomConfig:
    months = credential.get("history_months")
    if months is None:
        months = DEFAULT_HISTORY_MONTHS
    if isinstance(months, bool) or not isinstance(months, int):
        raise ConnectorPermissionError("The Zoom history must be a whole number of months.")
    if not 1 <= months <= MAX_HISTORY_MONTHS:
        raise ConnectorPermissionError(
            f"The Zoom history must be between 1 and {MAX_HISTORY_MONTHS} months."
        )
    return ZoomConfig(history_months=months)
