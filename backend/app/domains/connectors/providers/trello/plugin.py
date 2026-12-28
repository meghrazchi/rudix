"""Plugs the Trello adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.trello.adapter import TrelloConnectorAdapter
from app.domains.connectors.providers.trello.registration import PROVIDER_KEY

ADAPTER = TrelloConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
