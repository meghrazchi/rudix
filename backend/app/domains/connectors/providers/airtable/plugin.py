"""Plugs the Airtable adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.airtable.adapter import AirtableConnectorAdapter
from app.domains.connectors.providers.airtable.registration import PROVIDER_KEY

ADAPTER = AirtableConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
