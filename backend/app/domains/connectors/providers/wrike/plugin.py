"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.wrike.adapter import WrikeAdapter

PROVIDER_KEY = "wrike"
ADAPTER = WrikeAdapter()
