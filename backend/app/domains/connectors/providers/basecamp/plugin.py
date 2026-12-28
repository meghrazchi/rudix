"""Plugs the Basecamp adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.basecamp.adapter import BasecampAdapter
from app.domains.connectors.providers.basecamp.registration import PROVIDER_KEY

ADAPTER = BasecampAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
