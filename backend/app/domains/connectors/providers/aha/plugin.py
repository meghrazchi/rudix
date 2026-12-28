"""Plugs the Aha! adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.aha.adapter import AhaConnectorAdapter
from app.domains.connectors.providers.aha.registration import PROVIDER_KEY

ADAPTER = AhaConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
