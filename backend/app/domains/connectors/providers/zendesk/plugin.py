"""Plugs the Zendesk adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.zendesk.adapter import ZendeskConnectorAdapter
from app.domains.connectors.providers.zendesk.registration import PROVIDER_KEY

ADAPTER = ZendeskConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
