"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.asana.adapter import AsanaAdapter

PROVIDER_KEY = "asana"
ADAPTER = AsanaAdapter()
