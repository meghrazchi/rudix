"""Plugs the Smartsheet adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.smartsheet.adapter import SmartsheetConnectorAdapter
from app.domains.connectors.providers.smartsheet.registration import PROVIDER_KEY

ADAPTER = SmartsheetConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
