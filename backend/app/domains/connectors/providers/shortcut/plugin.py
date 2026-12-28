"""Plugs the Shortcut adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.shortcut.adapter import ShortcutConnectorAdapter
from app.domains.connectors.providers.shortcut.registration import PROVIDER_KEY

ADAPTER = ShortcutConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
