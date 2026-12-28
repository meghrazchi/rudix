"""Plugs the Contentful adapter into the sync engine."""

from __future__ import annotations

from app.domains.connectors.providers.contentful.adapter import ContentfulConnectorAdapter
from app.domains.connectors.providers.contentful.registration import PROVIDER_KEY

ADAPTER = ContentfulConnectorAdapter()

__all__ = ["ADAPTER", "PROVIDER_KEY"]
