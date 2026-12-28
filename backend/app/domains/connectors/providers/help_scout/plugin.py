"""Plugs the Help Scout adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.help_scout.adapter import HelpScoutConnectorAdapter
from app.domains.connectors.providers.help_scout.registration import PROVIDER_KEY

ADAPTER = HelpScoutConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
