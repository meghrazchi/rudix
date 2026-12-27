"""Plugs the monday.com adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.monday.adapter import MondayConnectorAdapter
from app.domains.connectors.providers.monday.registration import PROVIDER_KEY

ADAPTER = MondayConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
