"""Plugs the Coda adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.coda.adapter import CodaConnectorAdapter
from app.domains.connectors.providers.coda.registration import PROVIDER_KEY

ADAPTER = CodaConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
