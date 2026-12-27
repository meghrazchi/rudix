"""Plugs the Freshdesk adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.freshdesk.adapter import FreshdeskConnectorAdapter
from app.domains.connectors.providers.freshdesk.registration import PROVIDER_KEY

ADAPTER = FreshdeskConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
