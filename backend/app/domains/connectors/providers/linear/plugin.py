"""Plugs the Linear adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.linear.adapter import LinearConnectorAdapter
from app.domains.connectors.providers.linear.registration import PROVIDER_KEY

ADAPTER = LinearConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
