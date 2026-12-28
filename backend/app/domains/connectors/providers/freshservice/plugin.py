"""Plugs the Freshservice adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.freshservice.adapter import FreshserviceConnectorAdapter
from app.domains.connectors.providers.freshservice.registration import PROVIDER_KEY

ADAPTER = FreshserviceConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
