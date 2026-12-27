"""Plugs the Intercom adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.intercom.adapter import IntercomConnectorAdapter
from app.domains.connectors.providers.intercom.registration import PROVIDER_KEY

ADAPTER = IntercomConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
