"""Plugs the Productboard adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.productboard.adapter import ProductboardConnectorAdapter
from app.domains.connectors.providers.productboard.registration import PROVIDER_KEY

ADAPTER = ProductboardConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
