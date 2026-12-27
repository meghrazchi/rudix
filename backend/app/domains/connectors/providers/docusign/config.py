"""The connection's settings, checked."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from app.domains.connectors.providers.docusign.registration import (
    DEFAULT_HISTORY_MONTHS,
    GUID_PATTERN,
    MAX_HISTORY_MONTHS,
)
from app.domains.connectors.services.provider_adapter import ConnectorPermissionError

_DAYS_PER_MONTH = 30.44


@dataclass(frozen=True)
class Settings:
    history_months: int
    # Lowercase; empty for the person's default account.
    account_id: str

    def oldest(self, now: datetime) -> datetime:
        """Envelopes completed before this time are not synced."""
        return now - timedelta(days=self.history_months * _DAYS_PER_MONTH)


def parse_settings(credential: Mapping[str, Any]) -> Settings:
    months = credential.get("history_months")
    if months is None:
        months = DEFAULT_HISTORY_MONTHS
    if (
        not isinstance(months, int)
        or isinstance(months, bool)
        or not 1 <= months <= MAX_HISTORY_MONTHS
    ):
        raise ConnectorPermissionError(
            f"Months of history must be a number from 1 to {MAX_HISTORY_MONTHS}."
        )
    account_id = str(credential.get("account_id") or "").strip().lower()
    if account_id and re.fullmatch(GUID_PATTERN, account_id) is None:
        raise ConnectorPermissionError("The DocuSign account ID is not valid.")
    return Settings(history_months=months, account_id=account_id)
