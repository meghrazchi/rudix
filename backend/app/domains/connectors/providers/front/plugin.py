"""Plugs the Front adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.front.adapter import FrontConnectorAdapter
from app.domains.connectors.providers.front.registration import PROVIDER_KEY

ADAPTER = FrontConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
