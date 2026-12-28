"""Entry point found by ``provider_discovery``."""

from __future__ import annotations

from app.domains.connectors.providers.clickup.adapter import ClickUpAdapter

PROVIDER_KEY = "clickup"
ADAPTER = ClickUpAdapter()
