"""Plugs the Guru adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.guru.adapter import GuruConnectorAdapter
from app.domains.connectors.providers.guru.registration import PROVIDER_KEY

ADAPTER = GuruConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
